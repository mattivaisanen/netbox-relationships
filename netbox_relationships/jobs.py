"""
Background job: rebuild the edge index once a day, so derived links stay
right even when a change didn't fire a signal (bulk SQL, restores, a prefix
added under existing IP addresses). Needs NetBox's RQ worker running.
"""
from core.choices import JobIntervalChoices
from netbox.jobs import JobRunner, system_job


@system_job(interval=JobIntervalChoices.INTERVAL_DAILY)
class RebuildRelationshipIndexJob(JobRunner):
    class Meta:
        name = 'Rebuild relationship index'

    def run(self, *args, **kwargs):
        from .edges import rebuild
        counts = rebuild()
        summary = ', '.join(f'{k}={v}' for k, v in sorted(counts.items())) or 'none'
        self.logger.info(f'Edges by origin: {summary}')


class RefreshNetworkJob(JobRunner):
    """
    Work out the network links again after cables, interfaces, IP addresses
    or tags changed. Queued by signals.schedule_network_refresh(), a few
    seconds after the change, so a burst of edits (replacing a switch with
    all its ports) shares one run.
    """
    class Meta:
        name = 'Refresh network links'

    def run(self, *args, **kwargs):
        from .edges import refresh_network
        added, removed = refresh_network()
        self.logger.info(f'Network links: {added} added, {removed} removed')


#: Job states that mean "a refresh is still to come". A running job is not
#: in here: it may already have read the network, so a later change queues
#: its own run.
WAITING = ('pending', 'scheduled')


def refresh_waiting():
    """True while a network refresh is queued or running (pages show a notice)."""
    from datetime import timedelta

    from django.utils import timezone

    from core.models import Job

    # A refresh waiting for longer than this means no worker is running: say nothing rather than forever.
    since = timezone.now() - timedelta(minutes=15)
    return Job.objects.filter(
        name=RefreshNetworkJob.name, status__in=WAITING + ('running',), created__gte=since,
    ).exists()


def queue_network_refresh(delay):
    """Queue one refresh `delay` seconds from now, unless one is already waiting."""
    from datetime import timedelta

    from django.utils import timezone

    from core.models import Job

    if Job.objects.filter(name=RefreshNetworkJob.name, status__in=WAITING).exists():
        return
    RefreshNetworkJob.enqueue(schedule_at=timezone.now() + timedelta(seconds=delay) if delay else None)

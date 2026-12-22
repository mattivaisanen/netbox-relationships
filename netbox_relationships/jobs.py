"""
Background job: rebuild the edge index once a day, so derived links stay
right even when a change didn't fire a signal (bulk SQL, restores, a prefix
added under existing IP addresses). Needs NetBox's RQ worker running.
"""
from core.choices import JobIntervalChoices
from netbox.jobs import JobRunner, system_job

from . import settings


class _IndexJob(JobRunner):
    """Base class: every run, the nightly one included, gets the `job_timeout` setting."""

    @classmethod
    def enqueue(cls, *args, **kwargs):
        kwargs.setdefault('job_timeout', settings.get('job_timeout'))
        return super().enqueue(*args, **kwargs)


@system_job(interval=JobIntervalChoices.INTERVAL_DAILY)
class RebuildRelationshipIndexJob(_IndexJob):
    class Meta:
        name = 'Rebuild relationship index'

    def run(self, *args, **kwargs):
        from .edges import rebuild
        counts = rebuild()
        summary = ', '.join(f'{k}={v}' for k, v in sorted(counts.items())) or 'none'
        self.logger.info(f'Edges by origin: {summary}')


class RefreshNetworkJob(_IndexJob):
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

#: A job still waiting this long after it was due was lost (no worker, or
#: Redis restarted and dropped its queue). It no longer counts as waiting,
#: so a new change queues a fresh refresh instead of none ever again.
STALE_MINUTES = 15


def _recent(job_class, statuses):
    """Jobs of `job_class` in `statuses` that are not stale (see STALE_MINUTES)."""
    from datetime import timedelta

    from django.db.models import Q
    from django.utils import timezone

    from core.models import Job

    since = timezone.now() - timedelta(minutes=STALE_MINUTES)
    # A scheduled job is due at `scheduled`, any other at `created`.
    due = Q(scheduled__isnull=False, scheduled__gte=since) | Q(scheduled__isnull=True, created__gte=since)
    return Job.objects.filter(due, name=job_class.name, status__in=statuses)


def refresh_waiting():
    """True while a network refresh is queued or running (pages show a notice)."""
    return _recent(RefreshNetworkJob, WAITING + ('running',)).exists()


def queue_network_refresh(delay):
    """Queue one refresh `delay` seconds from now, unless one is already waiting."""
    from datetime import timedelta

    from django.utils import timezone

    if _recent(RefreshNetworkJob, WAITING).exists():
        return
    RefreshNetworkJob.enqueue(schedule_at=timezone.now() + timedelta(seconds=delay) if delay else None)


def rebuild_waiting():
    """True while a full rebuild started from the Links page waits or runs (the nightly one doesn't count)."""
    return _recent(RebuildRelationshipIndexJob, ('pending', 'running')).exists()

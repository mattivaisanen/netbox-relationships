"""Models and content types by their label ("dcim.device")."""
from django.apps import apps
from django.contrib.contenttypes.models import ContentType


def model_of(label):
    """The model class behind a label."""
    return apps.get_model(label)


def content_type_of(label):
    """The content type behind a label. Django caches these, so repeated calls cost nothing."""
    app_label, model_name = label.split('.')
    return ContentType.objects.get_by_natural_key(app_label, model_name)


def ct_id_of(label):
    return content_type_of(label).pk

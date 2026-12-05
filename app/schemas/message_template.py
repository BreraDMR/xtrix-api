from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator

from app.api.core import notification_templates

TemplateKind = Literal["booking_created", "booking_reminder", "booking_changed", "booking_cancelled"]
TemplateLanguage = Literal["en", "ru", "cz"]
# the literals are what openapi shows; they must be the renderer's lists
assert set(get_args(TemplateKind)) == set(notification_templates.TEMPLATE_KINDS)
assert set(get_args(TemplateLanguage)) == set(notification_templates.TEMPLATE_LANGUAGES)


def _checked(value: str) -> str:
    if not value.strip():
        raise ValueError("Must not be empty")
    if not notification_templates.template_text_valid(value):
        raise ValueError("Use only these placeholders: " + ", ".join(
            "{" + name + "}" for name in notification_templates.TEMPLATE_VARIABLES))
    return value


class MessageTemplateIn(BaseModel):
    subject: str = Field(max_length=200)
    body: str = Field(max_length=4000)

    _subject = field_validator("subject")(_checked)
    _body = field_validator("body")(_checked)


class MessageTemplateSaveIn(MessageTemplateIn):
    kind: TemplateKind
    language: TemplateLanguage


class MessageTemplatePreviewIn(MessageTemplateSaveIn):
    pass


class MessageTemplateOut(BaseModel):
    kind: str
    language: str
    subject: str
    body: str
    # false: the built-in text is in use
    customized: bool
    default_subject: str
    default_body: str


class MessageTemplatesOut(BaseModel):
    variables: list[str]
    # the line Xtrix adds under every automatic message, per language
    footer: dict[str, str]
    templates: list[MessageTemplateOut]


class MessageTemplatePreviewOut(BaseModel):
    subject: str
    text: str

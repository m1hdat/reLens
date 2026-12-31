"""Remove contact details before review text leaves this machine."""
import re

PHONE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.-]?\d){9}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def redact(text):
    return EMAIL.sub("[email]", PHONE.sub("[số điện thoại]", text))

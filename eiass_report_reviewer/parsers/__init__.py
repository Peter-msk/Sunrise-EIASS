# -*- coding: utf-8 -*-
from .attachments import CompositeAttachmentParser, FileSequenceParser
from .base import EIASSParserAdapter
from .html_v1 import EIASSHtmlV1Adapter
from .registry import ParserAdapterRegistry

DEFAULT_PARSER_REGISTRY = ParserAdapterRegistry([EIASSHtmlV1Adapter()])

__all__ = [
    "CompositeAttachmentParser",
    "DEFAULT_PARSER_REGISTRY",
    "EIASSHtmlV1Adapter",
    "EIASSParserAdapter",
    "FileSequenceParser",
    "ParserAdapterRegistry",
]

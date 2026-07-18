class DocumentParseError(Exception):
    code = "parse_error"


class CorruptDocumentError(DocumentParseError):
    code = "corrupt"


class ProtectedDocumentError(DocumentParseError):
    code = "protected"


class UnsupportedDocumentError(DocumentParseError):
    code = "unsupported"


class NoTextError(DocumentParseError):
    code = "no_text"


class ResourceLimitError(DocumentParseError):
    code = "resource_limit"

from enum import Enum

class ErrorType(str , Enum):
    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    UNKNOWN = "UNKNOWN"

def classify_error(exc:Exception)-> ErrorType:#classifying an exception so the executor knows wherther the step should be retried or not 
    message = str(exc).lower()

    if "timeout" in message:
        return ErrorType.TRANSIENT

    if "connection" in message:
        return ErrorType.TRANSIENT

    if "tool not found" in message:
        return ErrorType.PERMANENT

    if "validation" in message:
        return ErrorType.PERMANENT

    return ErrorType.UNKNOWN
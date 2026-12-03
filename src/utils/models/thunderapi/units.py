from pydantic import BaseModel


class LocalizationModel(BaseModel):
    short: set
    long: str

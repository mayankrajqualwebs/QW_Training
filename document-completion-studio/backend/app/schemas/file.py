"""
File Response Schemas
=====================
Public metadata schemas for project file listings.
Never exposes internal object keys, signed URLs, or storage credentials.
"""

from datetime import datetime

from pydantic import BaseModel


class ProjectFileListItem(BaseModel):
    id: str
    name: str
    originalName: str
    contentType: str
    size: int
    status: str
    currentVersion: int
    createdAt: datetime
    updatedAt: datetime

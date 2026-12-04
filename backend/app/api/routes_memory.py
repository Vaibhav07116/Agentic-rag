"""Long-term memory (facts) CRUD.

Facts are injected into the answer prompt, so a user can teach the system
something durable ("our staging cluster is in eu-west-1") without re-uploading
a document.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.auth import CurrentUser, CurrentUserDep
from app.api.schemas import FactCreate
from app.db import repository

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("")
def list_facts(user: CurrentUser = CurrentUserDep):
    return {"facts": repository.list_facts(user.id)}


@router.post("", status_code=status.HTTP_201_CREATED)
def upsert_fact(payload: FactCreate, user: CurrentUser = CurrentUserDep):
    return repository.upsert_fact(
        user.id,
        key=payload.key,
        value=payload.value,
        source=payload.source,
        importance=payload.importance,
    )


@router.delete("/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_fact(key: str, user: CurrentUser = CurrentUserDep):
    if not repository.delete_fact(user.id, key):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fact not found.")
    return None

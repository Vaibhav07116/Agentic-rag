"""Conversation CRUD."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status

from app.api.auth import CurrentUser, CurrentUserDep
from app.api.schemas import ThreadCreate
from app.db import repository

router = APIRouter(prefix="/threads", tags=["threads"])


@router.get("")
def list_threads(user: CurrentUser = CurrentUserDep):
    return {"threads": repository.list_threads(user.id)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_thread(payload: ThreadCreate, user: CurrentUser = CurrentUserDep):
    return repository.create_thread(user.id, title=payload.title)


@router.get("/{thread_id}")
def get_thread(thread_id: uuid.UUID, user: CurrentUser = CurrentUserDep):
    thread = repository.get_thread(user.id, thread_id)
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")
    return {"thread": thread, "messages": repository.list_messages(thread_id)}


@router.delete("/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_thread(thread_id: uuid.UUID, user: CurrentUser = CurrentUserDep):
    if not repository.delete_thread(user.id, thread_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")
    return None

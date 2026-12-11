"""项目工作区:把会话和长期记忆按"课题"分组。删除项目不删会话,只是让它们回到"未归属"。"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session, select

from auth import current_user, owned_conversation
from db import get_session
from errors import AppError, forbidden, not_found
from models import Conversation, MemoryItem, Project, User, now

router = APIRouter(tags=["projects"])


class ProjectBody(BaseModel):
    name: str | None = None
    description: str | None = None


def owned_project(session: Session, project_id: str, user: User) -> Project:
    p = session.get(Project, project_id)
    if not p:
        raise not_found("项目")
    if p.user_id != user.id:
        raise forbidden()
    return p


def _dict(p: Project) -> dict:
    return {"id": p.id, "name": p.name, "description": p.description,
            "created_at": p.created_at, "updated_at": p.updated_at}


@router.get("/projects")
def list_projects(session: Session = Depends(get_session), user: User = Depends(current_user)):
    return [_dict(p) for p in session.exec(
        select(Project).where(Project.user_id == user.id).order_by(Project.updated_at.desc()))]


@router.post("/projects")
def create_project(body: ProjectBody, session: Session = Depends(get_session), user: User = Depends(current_user)):
    name = (body.name or "").strip()
    if not name:
        raise AppError("VALIDATION_ERROR", "项目名称不能为空")
    p = Project(user_id=user.id, name=name[:100], description=(body.description or "").strip()[:500] or None)
    session.add(p)
    session.commit()
    return _dict(p)


@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: ProjectBody, session: Session = Depends(get_session),
                   user: User = Depends(current_user)):
    p = owned_project(session, project_id, user)
    if body.name is not None:
        if not body.name.strip():
            raise AppError("VALIDATION_ERROR", "项目名称不能为空")
        p.name = body.name.strip()[:100]
    if body.description is not None:
        p.description = body.description.strip()[:500] or None
    p.updated_at = now()
    session.add(p)
    session.commit()
    return _dict(p)


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    p = owned_project(session, project_id, user)
    for c in session.exec(select(Conversation).where(Conversation.project_id == p.id)):
        c.project_id = None
        session.add(c)
    for m in session.exec(select(MemoryItem).where(MemoryItem.project_id == p.id)):
        m.is_active = False  # 项目级记忆随项目失效
        session.add(m)
    session.delete(p)
    session.commit()
    return {"status": "deleted"}


class AssignBody(BaseModel):
    project_id: str | None = None  # null = 移出项目


@router.patch("/conversations/{conv_id}/project")
def assign_project(conv_id: str, body: AssignBody, session: Session = Depends(get_session),
                   user: User = Depends(current_user)):
    conv = owned_conversation(session, conv_id, user)
    if body.project_id:
        owned_project(session, body.project_id, user)
    conv.project_id = body.project_id
    conv.updated_at = now()
    session.add(conv)
    session.commit()
    return {"id": conv.id, "project_id": conv.project_id}

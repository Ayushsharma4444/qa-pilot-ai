import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Text, DateTime, ForeignKey, Integer, Float
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .database import Base

def uid(): return str(uuid.uuid4())
def now(): return datetime.now(timezone.utc)
class Project(Base):
    __tablename__ = 'projects'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    website_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    figma_url: Mapped[str | None] = mapped_column(String(2048))
    viewport_width: Mapped[int] = mapped_column(Integer, default=1440)
    viewport_height: Mapped[int] = mapped_column(Integer, default=900)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    screens = relationship('Screen', back_populates='project', cascade='all, delete-orphan')
    runs = relationship('TestRun', back_populates='project', cascade='all, delete-orphan')
    documents = relationship('ProjectDocument', back_populates='project', cascade='all, delete-orphan')
class ProjectDocument(Base):
    __tablename__='project_documents'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id', ondelete='CASCADE'), index=True)
    screen_id: Mapped[str | None] = mapped_column(ForeignKey('screens.id', ondelete='CASCADE'), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(30))
    path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    project = relationship('Project', back_populates='documents')
    screen = relationship('Screen', back_populates='documents')
class Screen(Base):
    __tablename__='screens'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id', ondelete='CASCADE'), index=True)
    name: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(500), default='')
    screenshot_path: Mapped[str | None] = mapped_column(Text)
    figma_node_id: Mapped[str | None] = mapped_column(String(100))
    mapping_confidence: Mapped[float | None] = mapped_column(Float)
    confluence_url: Mapped[str | None] = mapped_column(String(2048))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    project = relationship('Project', back_populates='screens')
    documents = relationship('ProjectDocument', back_populates='screen', cascade='all, delete-orphan')
class TestRun(Base):
    __tablename__='test_runs'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id', ondelete='CASCADE'), index=True)
    status: Mapped[str] = mapped_column(String(30), default='queued')
    mode: Mapped[str] = mapped_column(String(30), default='browser')
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    blocked: Mapped[int] = mapped_column(Integer, default=0)
    report_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    project = relationship('Project', back_populates='runs')
    executions = relationship('TestExecution', back_populates='run', cascade='all, delete-orphan')
class TestExecution(Base):
    __tablename__='test_executions'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    run_id: Mapped[str] = mapped_column(ForeignKey('test_runs.id', ondelete='CASCADE'), index=True)
    screen_id: Mapped[str | None] = mapped_column(ForeignKey('screens.id', ondelete='SET NULL'))
    case_id: Mapped[str] = mapped_column(String(100), default='')
    scenario: Mapped[str] = mapped_column(Text)
    expected: Mapped[str] = mapped_column(Text, default='')
    actual: Mapped[str] = mapped_column(Text, default='')
    status: Mapped[str] = mapped_column(String(30))
    failure_reason: Mapped[str] = mapped_column(Text, default='')
    evidence_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    run = relationship('TestRun', back_populates='executions')

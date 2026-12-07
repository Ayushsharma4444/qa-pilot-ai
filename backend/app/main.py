from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import select, func, inspect
from pydantic import BaseModel, HttpUrl, Field
from pathlib import Path
from urllib.parse import urlparse, urljoin, urldefrag
import uuid, shutil, asyncio, re, os, time
from .database import Base, engine, get_db, SessionLocal
from .models import Project, ProjectDocument, Screen, TestRun, TestExecution
from .config import settings
from .services import github_cli_status, generate_ai_text, validate_public_url, validate_confluence_url, ALLOWED_EXT, parse_test_cases, extract_document, make_report

Base.metadata.create_all(bind=engine)
# SQLite/PostgreSQL deployments may already have project_documents tables created by an older build.
try:
    with engine.begin() as connection:
        columns = {column['name'] for column in inspect(connection).get_columns('project_documents')}
        if 'screen_id' not in columns:
            connection.exec_driver_sql('ALTER TABLE project_documents ADD COLUMN screen_id VARCHAR(36)')
except Exception:
    # The column is normally added by create_all for a fresh database; startup remains usable for existing
    # databases where DDL is already managed externally.
    pass

# SQLite/PostgreSQL deployments may already have project_documents tables created by an older build.
try:
    with engine.begin() as connection:
        screen_columns = {column['name'] for column in inspect(connection).get_columns('screens')}
        if 'confluence_url' not in screen_columns:
            connection.exec_driver_sql('ALTER TABLE screens ADD COLUMN confluence_url VARCHAR(2048)')
except Exception:
    pass

app=FastAPI(title='TestPilot AI API', version='1.0.0', description='Screen-wise web QA automation and evidence reporting')
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.cors_origins.split(',')], allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
app.mount('/storage', StaticFiles(directory=settings.storage_dir), name='storage')
class ProjectIn(BaseModel):
    name: str=Field(min_length=2,max_length=180)
    website_url: str
    figma_url: str | None=None
    viewport_width: int=Field(default=1440,ge=320,le=3840)
    viewport_height: int=Field(default=900,ge=320,le=2160)
class ScreenIn(BaseModel):
    name: str
    url: str
    confluence_url: str | None = None

class AITextIn(BaseModel):
    prompt: str=Field(min_length=1,max_length=20000)
    system_prompt: str=Field(default='You are a helpful QA engineering assistant.',max_length=5000)

def project_dict(p): return {'id':p.id,'name':p.name,'website_url':p.website_url,'figma_url':p.figma_url,'viewport_width':p.viewport_width,'viewport_height':p.viewport_height,'created_at':p.created_at,'screen_count':len(p.screens),'run_count':len(p.runs)}
def run_job(run_id):
    db=SessionLocal()
    run=None
    try:
        run=db.get(TestRun,run_id)
        if not run:
            return
        project=db.get(Project,run.project_id)
        if not project:
            run.status='failed'
            db.commit()
            return

        run.status='running'
        db.commit()
        docs=db.scalars(select(ProjectDocument).where(ProjectDocument.project_id==project.id)).all()
        screens=db.scalars(select(Screen).where(Screen.project_id==project.id)).all()
        executions=[]

        if not screens:
            executions=[TestExecution(
                run_id=run.id,
                case_id='NO-SCREEN',
                scenario='Screen discovery prerequisite',
                expected='At least one project screen',
                actual='',
                status='BLOCKED',
                failure_reason='Discover or add at least one screen before starting a run.',
            )]
        else:
            screen_cases=[]
            for screen in screens:
                case_docs=[d for d in docs if d.screen_id==screen.id and d.kind=='test_cases']
                for case_doc in case_docs:
                    try:
                        for case in parse_test_cases(case_doc.path):
                            screen_cases.append((screen,case))
                    except Exception as ex:
                        executions.append(TestExecution(
                            run_id=run.id,
                            screen_id=screen.id,
                            case_id='PARSE-ERROR',
                            scenario='Test sheet parsing',
                            expected='Valid XLSX or CSV test cases',
                            actual='',
                            status='BLOCKED',
                            failure_reason=f'Could not parse test sheet {case_doc.filename}: {ex}',
                        ))

            if not screen_cases and not executions:
                executions=[TestExecution(
                    run_id=run.id,
                    case_id='NO-TEST-CASES',
                    scenario='Screen test-sheet prerequisite',
                    expected='At least one test case sheet attached to a screen',
                    actual='',
                    status='BLOCKED',
                    failure_reason='Upload a test case XLSX/CSV to at least one screen before starting a run.',
                )]

            if screen_cases:
                try:
                    from playwright.sync_api import sync_playwright
                    with sync_playwright() as p:
                        browser=p.chromium.launch(headless=True)
                        try:
                            for screen,case in screen_cases:
                                page=browser.new_page(viewport={'width':project.viewport_width,'height':project.viewport_height})
                                console_errors=[]
                                page.on('pageerror',lambda e: console_errors.append(str(e)))
                                shot=None
                                try:
                                    page.goto(screen.url,wait_until='domcontentloaded',timeout=30000)
                                    page.wait_for_timeout(700)
                                    actual=f"Page loaded: {page.title()} ({page.url})"
                                    status='PASS' if page.url.startswith(project.website_url.rstrip('/')) and not console_errors else 'FAIL'
                                    reason='; '.join(console_errors[:3]) if console_errors else ('' if status=='PASS' else 'Navigation redirected outside project origin.')
                                    evidence=Path(settings.storage_dir)/'evidence'/run.id
                                    evidence.mkdir(parents=True,exist_ok=True)
                                    shot=evidence/f"{screen.id[:8]}-{re.sub('[^a-zA-Z0-9_-]','_',case['case_id'])}.png"
                                    page.screenshot(path=str(shot),full_page=True)
                                except Exception as ex:
                                    actual=''
                                    status='BLOCKED'
                                    reason=str(ex)
                                executions.append(TestExecution(
                                    run_id=run.id,
                                    screen_id=screen.id,
                                    case_id=case['case_id'],
                                    scenario=case['scenario'],
                                    expected=case['expected'],
                                    actual=actual,
                                    status=status,
                                    failure_reason=reason,
                                    evidence_path=f"/storage/evidence/{run.id}/{shot.name}" if shot else None,
                                ))
                                page.close()
                        finally:
                            browser.close()
                except Exception as ex:
                    for screen,case in screen_cases:
                        executions.append(TestExecution(
                            run_id=run.id,
                            screen_id=screen.id,
                            case_id=case['case_id'],
                            scenario=case['scenario'],
                            expected=case['expected'],
                            actual='',
                            status='BLOCKED',
                            failure_reason=f'Browser execution unavailable: {ex}',
                        ))

        db.add_all(executions)
        db.flush()
        run.total=len(executions)
        run.passed=sum(e.status=='PASS' for e in executions)
        run.failed=sum(e.status=='FAIL' for e in executions)
        run.blocked=sum(e.status=='BLOCKED' for e in executions)
        run.status='completed' if run.failed==0 and run.blocked==0 else ('partial' if run.passed or run.failed else 'blocked')

        out=Path(settings.storage_dir)/'reports'/f'{run.id}-test-execution.xlsx'
        out.parent.mkdir(parents=True,exist_ok=True)
        make_report(run,executions,str(out))
        run.report_path=str(out)
        db.commit()
    except Exception as ex:
        db.rollback()
        if run:
            run=db.get(TestRun,run_id)
            run.status='failed'
            executions=[TestExecution(
                run_id=run.id,
                case_id='RUN-ERROR',
                scenario='Test run execution',
                expected='Successful report and browser execution',
                actual='',
                status='BLOCKED',
                failure_reason=f'Run failed: {ex}',
            )]
            db.add_all(executions)
            db.flush()
            run.total=1
            run.passed=0
            run.failed=0
            run.blocked=1
            try:
                out=Path(settings.storage_dir)/'reports'/f'{run.id}-test-execution.xlsx'
                out.parent.mkdir(parents=True,exist_ok=True)
                make_report(run,executions,str(out))
                run.report_path=str(out)
            except Exception:
                run.report_path=None
            db.commit()
    finally:
        db.close()

@app.get('/api/health')
def health():
    provider=settings.llm_provider.strip().lower()
    if provider=='github_cli':
        cli_status=github_cli_status()
        configured=cli_status['configured']
        ai_mode='github_cli' if configured else 'not_configured'
    else:
        configured=provider in ('copilot','github','github_models') and bool(settings.github_token.strip())
        ai_mode='copilot' if configured else ('mock' if provider=='mock' else 'not_configured')
    return {'status':'ok','database':'connected','llm_provider':provider,'ai_mode':ai_mode,'note':'AI provider uses GitHub CLI authentication when configured.'}

@app.get('/api/ai/status')
def ai_status():
    provider=settings.llm_provider.strip().lower()
    if provider=='github_cli':
        return github_cli_status()
    configured=provider in ('copilot','github','github_models') and bool(settings.github_token.strip())
    return {'provider':provider,'configured':configured,'model':settings.model_name,'endpoint':'GitHub Models'}

@app.post('/api/ai/generate')
def ai_generate(payload:AITextIn):
    try:
        return generate_ai_text(payload.prompt,payload.system_prompt)
    except (ValueError,RuntimeError) as ex:
        raise HTTPException(503,str(ex))

@app.post('/api/projects')
def create_project(payload:ProjectIn,db:Session=Depends(get_db)):
    try: validate_public_url(payload.website_url)
    except ValueError as e: raise HTTPException(422,str(e))
    p=Project(**payload.model_dump()); db.add(p); db.commit(); db.refresh(p); return project_dict(p)
@app.get('/api/projects')
def list_projects(db:Session=Depends(get_db)): return [project_dict(p) for p in db.scalars(select(Project).order_by(Project.created_at.desc())).all()]
@app.get('/api/projects/{project_id}')
def get_project(project_id:str,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,'Project not found')
    return project_dict(p)
@app.put('/api/projects/{project_id}')
def update_project(project_id:str,payload:ProjectIn,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,'Project not found')
    try: validate_public_url(payload.website_url)
    except ValueError as e: raise HTTPException(422,str(e))
    for k,v in payload.model_dump().items(): setattr(p,k,v)
    db.commit(); db.refresh(p); return project_dict(p)
@app.delete('/api/projects/{project_id}')
def delete_project(project_id:str,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,'Project not found')
    db.delete(p); db.commit(); return {'deleted':True}
@app.post('/api/projects/{project_id}/documents')
async def upload_document_legacy(project_id:str,kind:str,file:UploadFile=File(...),db:Session=Depends(get_db)):
    raise HTTPException(422,'Documents must be uploaded for an individual screen. Use /api/projects/{project_id}/screens/{screen_id}/documents.')

@app.post('/api/projects/{project_id}/screens/{screen_id}/documents')
async def upload_screen_document(project_id:str,screen_id:str,kind:str,file:UploadFile=File(...),db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,'Project not found')
    screen=db.get(Screen,screen_id)
    if not screen or screen.project_id!=project_id: raise HTTPException(404,'Screen not found')
    ext=Path(file.filename or '').suffix.lower()
    if ext not in ALLOWED_EXT: raise HTTPException(415,'Supported formats: XLSX, CSV, PDF, DOCX')
    if kind not in ('test_cases','dr','reference'): raise HTTPException(422,'kind must be test_cases, dr, or reference')
    if kind=='test_cases' and ext not in ('.xlsx','.csv'): raise HTTPException(422,'Test case sheets must be XLSX or CSV')
    if kind in ('dr','reference') and ext not in ('.pdf','.docx'): raise HTTPException(422,'Requirement documents must be PDF or DOCX')

    data=await file.read(settings.max_upload_mb*1024*1024+1)
    if len(data)>settings.max_upload_mb*1024*1024: raise HTTPException(413,'File exceeds upload size limit')
    folder=Path(settings.storage_dir)/'uploads'/project_id/screen_id
    folder.mkdir(parents=True,exist_ok=True)
    safe=f'{uuid.uuid4().hex}{ext}'; dest=folder/safe; dest.write_bytes(data)
    doc=ProjectDocument(project_id=project_id,screen_id=screen_id,filename=file.filename or safe,kind=kind,path=str(dest))
    db.add(doc); db.commit(); db.refresh(doc)

    extracted=''
    if kind in ('dr','reference'):
        try: extracted=extract_document(str(dest))[:50000]
        except Exception as e: extracted=f'Extraction failed: {e}'
    cases=len(parse_test_cases(str(dest))) if kind=='test_cases' else 0
    return {'id':doc.id,'screen_id':screen_id,'filename':doc.filename,'kind':kind,'test_case_count':cases,'extracted_text_preview':extracted[:3000]}

@app.get('/api/projects/{project_id}/screens/{screen_id}/documents')
def screen_documents(project_id:str,screen_id:str,db:Session=Depends(get_db)):
    screen=db.get(Screen,screen_id)
    if not screen or screen.project_id!=project_id: raise HTTPException(404,'Screen not found')
    docs=db.scalars(select(ProjectDocument).where(ProjectDocument.project_id==project_id,ProjectDocument.screen_id==screen_id).order_by(ProjectDocument.created_at.desc())).all()
    return [{'id':d.id,'screen_id':d.screen_id,'filename':d.filename,'kind':d.kind,'created_at':d.created_at} for d in docs]

@app.get('/api/projects/{project_id}/documents')
def documents(project_id:str,db:Session=Depends(get_db)):
    docs=db.scalars(select(ProjectDocument).where(ProjectDocument.project_id==project_id).order_by(ProjectDocument.created_at.desc())).all()
    return [{'id':d.id,'screen_id':d.screen_id,'filename':d.filename,'kind':d.kind,'created_at':d.created_at} for d in docs]
@app.post('/api/projects/{project_id}/discover')
def discover(project_id:str,db:Session=Depends(get_db)):
    project=db.get(Project,project_id)
    if not project: raise HTTPException(404,'Project not found')
    try:
        validate_public_url(project.website_url)
        from playwright.sync_api import sync_playwright
        found=[]; origin=urlparse(project.website_url).netloc
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True); page=browser.new_page(viewport={'width':project.viewport_width,'height':project.viewport_height})
            queue=[(project.website_url,0)]; seen=set()
            while queue and len(found)<settings.max_crawl_pages:
                url,depth=queue.pop(0); url=urldefrag(url)[0]
                if url in seen or depth>2: continue
                seen.add(url)
                try:
                    page.goto(url,wait_until='domcontentloaded',timeout=20000); page.wait_for_timeout(300)
                    title=page.title() or urlparse(url).path or 'Home'
                    name=title[:250]
                    shotdir=Path(settings.storage_dir)/'screens'/project_id; shotdir.mkdir(parents=True,exist_ok=True)
                    shot=shotdir/f'{uuid.uuid5(uuid.NAMESPACE_URL,url)}.png'; page.screenshot(path=str(shot),full_page=True)
                    existing=db.scalar(select(Screen).where(Screen.project_id==project_id,Screen.url==url))
                    if not existing: db.add(Screen(project_id=project_id,name=name,url=url,title=title,screenshot_path=str(shot)))
                    found.append({'url':url,'title':title})
                    if depth<2:
                        for href in page.locator('a[href]').evaluate_all('(els)=>els.map(e=>e.href)'):
                            parsed=urlparse(href)
                            if parsed.netloc==origin and parsed.scheme in ('http','https') and href not in seen: queue.append((href,depth+1))
                except Exception: continue
            browser.close()
        db.commit(); return {'discovered':len(found),'screens':found,'status':'completed'}
    except Exception as e: raise HTTPException(503,f'Discovery could not run: {e}. Install Playwright Chromium and verify target accessibility.')
@app.post('/api/projects/{project_id}/screens')
def add_screen(project_id:str,payload:ScreenIn,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p:
        raise HTTPException(404,'Project not found')
    if urlparse(payload.url).netloc!=urlparse(p.website_url).netloc:
        raise HTTPException(422,'Screen URL must use the project website host')
    try:
        confluence_url=validate_confluence_url(payload.confluence_url)
    except ValueError as e:
        raise HTTPException(422,str(e))
    s=Screen(project_id=project_id,name=payload.name.strip(),url=payload.url.strip(),title=payload.name.strip(),confluence_url=confluence_url)
    db.add(s)
    db.commit()
    db.refresh(s)
    return {'id':s.id,'name':s.name,'url':s.url,'confluence_url':s.confluence_url}
@app.get('/api/projects/{project_id}/screens')
def screens(project_id:str,db:Session=Depends(get_db)):
    result=[]
    for s in db.scalars(select(Screen).where(Screen.project_id==project_id)).all():
        docs=db.scalars(select(ProjectDocument).where(ProjectDocument.project_id==project_id,ProjectDocument.screen_id==s.id).order_by(ProjectDocument.created_at.desc())).all()
        result.append({'id':s.id,'name':s.name,'url':s.url,'title':s.title,'confluence_url':s.confluence_url,'screenshot_url':f"/storage/{Path(s.screenshot_path).relative_to(settings.storage_dir)}" if s.screenshot_path else None,'figma_node_id':s.figma_node_id,'documents':[{'id':d.id,'filename':d.filename,'kind':d.kind,'created_at':d.created_at} for d in docs]})
    return result

@app.post('/api/projects/{project_id}/test-runs')
def start_run(project_id:str,bg:BackgroundTasks,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p: raise HTTPException(404,'Project not found')
    if not p.screens: raise HTTPException(409,'Discover or add at least one screen before starting a run.')
    screen_case_docs=db.scalars(select(ProjectDocument).where(ProjectDocument.project_id==project_id,ProjectDocument.screen_id.is_not(None),ProjectDocument.kind=='test_cases')).all()
    if not screen_case_docs: raise HTTPException(409,'Upload a test case XLSX/CSV to at least one screen before starting a run.')
    run=TestRun(project_id=project_id,status='queued'); db.add(run); db.commit(); db.refresh(run); bg.add_task(run_job,run.id); return {'id':run.id,'status':run.status}
@app.get('/api/projects/{project_id}/test-runs')
def list_runs(project_id:str,db:Session=Depends(get_db)):
    runs=[]
    for r in db.scalars(select(TestRun).where(TestRun.project_id==project_id).order_by(TestRun.created_at.desc())).all():
        report_ready=bool(r.report_path and Path(r.report_path).exists())
        runs.append({'id':r.id,'status':r.status,'total':r.total,'passed':r.passed,'failed':r.failed,'blocked':r.blocked,'report_ready':report_ready,'created_at':r.created_at})
    return runs
@app.get('/api/test-runs/{run_id}')
def run_detail(run_id:str,db:Session=Depends(get_db)):
    r=db.get(TestRun,run_id)
    if not r: raise HTTPException(404,'Run not found')
    return {'id':r.id,'project_id':r.project_id,'status':r.status,'total':r.total,'passed':r.passed,'failed':r.failed,'blocked':r.blocked,'executions':[{'id':e.id,'case_id':e.case_id,'scenario':e.scenario,'expected':e.expected,'actual':e.actual,'status':e.status,'failure_reason':e.failure_reason,'evidence_url':e.evidence_path} for e in r.executions]}
@app.get('/api/test-runs/{run_id}/report')
def download_report(run_id:str,db:Session=Depends(get_db)):
    r=db.get(TestRun,run_id)
    if not r:
        raise HTTPException(404,'Run not found')

    report=Path(r.report_path) if r.report_path else None
    if not report or not report.exists():
        out=Path(settings.storage_dir)/'reports'/f'{r.id}-test-execution.xlsx'
        out.parent.mkdir(parents=True,exist_ok=True)
        try:
            make_report(r,list(r.executions),str(out))
            r.report_path=str(out)
            db.commit()
            report=out
        except Exception as ex:
            raise HTTPException(500,f'Report could not be generated: {ex}')

    if not report.exists():
        raise HTTPException(404,'Report is not ready')
    return FileResponse(report,filename=f'testpilot-{run_id}.xlsx')
@app.get('/api/dashboard')
def dashboard(db:Session=Depends(get_db)):
    projects=db.scalars(select(Project)).all(); runs=db.scalars(select(TestRun)).all(); screens=db.scalar(select(func.count(Screen.id))) or 0
    return {'projects':len(projects),'screens':screens,'runs':len(runs),'passed':sum(r.passed for r in runs),'failed':sum(r.failed for r in runs),'defects':sum(r.failed for r in runs),'recent_projects':[project_dict(p) for p in projects[-5:][::-1]]}
@app.put('/api/projects/{project_id}/screens/{screen_id}')
def update_screen(project_id:str,screen_id:str,payload:ScreenIn,db:Session=Depends(get_db)):
    p=db.get(Project,project_id)
    if not p:
        raise HTTPException(404,'Project not found')
    s=db.get(Screen,screen_id)
    if not s or s.project_id!=project_id:
        raise HTTPException(404,'Screen not found')
    if urlparse(payload.url).netloc!=urlparse(p.website_url).netloc:
        raise HTTPException(422,'Screen URL must use the project website host')
    try:
        confluence_url=validate_confluence_url(payload.confluence_url)
    except ValueError as e:
        raise HTTPException(422,str(e))
    s.name=payload.name.strip()
    s.url=payload.url.strip()
    s.title=payload.name.strip()
    s.confluence_url=confluence_url
    db.commit(); db.refresh(s)
    return {'id':s.id,'name':s.name,'url':s.url,'confluence_url':s.confluence_url}

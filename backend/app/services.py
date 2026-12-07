import csv, io, re, ipaddress, socket, os, json
from pathlib import Path
from urllib.parse import urlparse, urljoin, urldefrag
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from .config import settings
import httpx, shutil, subprocess

ALLOWED_EXT={'.xlsx','.csv','.pdf','.docx'}
def validate_public_url(value: str):
    p=urlparse(value)
    if p.scheme not in ('http','https') or not p.hostname: raise ValueError('Enter a valid http(s) website URL.')
    host=p.hostname.lower()
    if host in ('localhost',) or host.endswith('.localhost') or host.endswith('.local'): raise ValueError('Local/private network targets are blocked for safety.')
    try:
        for info in socket.getaddrinfo(host, None):
            ip=ipaddress.ip_address(info[4][0])
            if not ip.is_global: raise ValueError('Private or non-public IP targets are blocked.')
    except socket.gaierror:
        # DNS may be unavailable in offline/demo environments; browser navigation still validates at runtime.
        pass
    return value

def validate_confluence_url(value: str | None):
    if not value:
        return None
    value=value.strip()
    p=urlparse(value)
    if p.scheme not in ('http','https') or not p.hostname:
        raise ValueError('Confluence URL must be a valid http(s) URL.')
    return value

def parse_test_cases(path: str):
    ext=Path(path).suffix.lower(); rows=[]
    if ext=='.csv':
        with open(path, newline='', encoding='utf-8-sig') as f: data=list(csv.DictReader(f))
    elif ext=='.xlsx':
        ws=load_workbook(path, data_only=True, read_only=True).active
        vals=list(ws.iter_rows(values_only=True)); headers=[str(x or '').strip() for x in vals[0]] if vals else []
        data=[dict(zip(headers,row)) for row in vals[1:]]
    else: return []
    def pick(row,*keys):
        normalized={re.sub(r'[^a-z0-9]','',str(k).lower()):v for k,v in row.items()}
        for k in keys:
            v=normalized.get(re.sub(r'[^a-z0-9]','',k.lower()))
            if v is not None and str(v).strip(): return str(v).strip()
        return ''
    for i,r in enumerate(data,1):
        scenario=pick(r,'Test Scenario','Test Description','Scenario','Title','Test Case')
        if not scenario: continue
        rows.append({'case_id':pick(r,'Test Case ID','Test ID','ID') or f'TC-{i:03d}', 'scenario':scenario,
                     'steps':pick(r,'Test Steps','Steps','Action'), 'expected':pick(r,'Expected Result','Expected'),
                     'screen':pick(r,'Screen','Module','Page'), 'priority':pick(r,'Priority')})
    return rows

def extract_document(path: str):
    ext=Path(path).suffix.lower()
    if ext=='.pdf':
        from pypdf import PdfReader
        return '\n'.join(p.extract_text() or '' for p in PdfReader(path).pages)
    if ext=='.docx':
        from docx import Document
        d=Document(path); return '\n'.join(p.text for p in d.paragraphs)
    return ''

def make_report(run, executions, output):
    output_path=Path(output)
    output_path.parent.mkdir(parents=True,exist_ok=True)
    wb=Workbook(); summary=wb.active; summary.title='Summary'
    summary.append(['TestPilot AI — Test Execution Summary'])
    summary.append(['Run ID',run.id])
    summary.append(['Status',run.status])
    summary.append(['Total',run.total])
    summary.append(['Passed',run.passed])
    summary.append(['Failed',run.failed])
    summary.append(['Blocked',run.blocked])
    ws=wb.create_sheet('All Results')
    headers=['Test Case ID','Screen','Scenario','Expected Result','Actual Result','Status','Failure Reason','Evidence']
    ws.append(headers)
    for e in executions:
        ws.append([e.case_id,e.screen_id or '',e.scenario,e.expected,e.actual,e.status,e.failure_reason,e.evidence_path or ''])
    for sh in wb.worksheets:
        sh.freeze_panes='A2'
        sh.auto_filter.ref=sh.dimensions
        for c in sh[1]:
            c.font=Font(bold=True,color='FFFFFF')
            c.fill=PatternFill('solid',fgColor='172033')
        for col in sh.columns:
            letter=get_column_letter(col[0].column)
            sh.column_dimensions[letter].width=min(max(max((len(str(c.value or '')) for c in col),default=0)+2,14),55)
        for row in sh.iter_rows(min_row=2):
            for c in row:
                if c.column==6 and c.value:
                    c.fill=PatternFill('solid',fgColor={'PASS':'D1FAE5','FAIL':'FEE2E2','BLOCKED':'FEF3C7','NOT TESTED':'E5E7EB'}.get(str(c.value),'FFFFFF'))
    wb.save(output_path)
    if not output_path.exists():
        raise IOError(f'Report file was not created: {output_path}')

def generate_ai_text(prompt: str, system_prompt: str = "You are a helpful QA engineering assistant.") -> dict:
    provider=settings.llm_provider.strip().lower()
    if provider in ('mock', ''):
        return {'provider':'mock','model':settings.model_name,'text':'Mock AI response: no external model is configured.','configured':False}

    if provider not in ('copilot','github','github_models','github_cli'):
        raise ValueError("LLM_PROVIDER must be 'github_cli', 'copilot', 'github', 'github_models', or 'mock'")

    if provider=='github_cli':
        try:
            token=github_cli_token()
        except RuntimeError as ex:
            return {'provider':'github_cli','model':settings.model_name,'text':'GitHub CLI authentication is required. Run `gh auth login` and try again.','configured':False,'detail':str(ex)}
    else:
        token=settings.github_token.strip()
        if not token:
            return {'provider':'copilot','model':settings.model_name,'text':'GitHub Copilot/GitHub Models is not configured.','configured':False}

    payload={'model':settings.model_name,'messages':[{'role':'system','content':system_prompt},{'role':'user','content':prompt}],'temperature':0.2}
    headers={'Authorization':f'Bearer {token}','Accept':'application/json','Content-Type':'application/json'}
    try:
        with httpx.Client(timeout=settings.request_timeout_seconds) as client:
            response=client.post(settings.github_models_endpoint,headers=headers,json=payload)
            response.raise_for_status()
            data=response.json()
        text=data['choices'][0]['message']['content']
        return {'provider':provider,'model':settings.model_name,'text':text,'configured':True}
    except httpx.HTTPStatusError as ex:
        detail=ex.response.text[:500]
        raise RuntimeError(f'GitHub Copilot/GitHub Models request failed ({ex.response.status_code}): {detail}') from ex
    except (httpx.RequestError,KeyError,IndexError,TypeError,ValueError) as ex:
        raise RuntimeError(f'GitHub Copilot/GitHub Models request failed: {ex}') from ex

def github_cli_status() -> dict:
    cli_path=settings.github_cli_path or 'gh'
    executable=shutil.which(cli_path) or (cli_path if cli_path != 'gh' and Path(cli_path).is_file() else None)
    if not executable:
        return {'provider':'github_cli','configured':False,'installed':False,'authenticated':False,'model':settings.model_name,'detail':'GitHub CLI is not installed or not available on PATH.'}

    try:
        auth=subprocess.run(
            [executable,'auth','status','--hostname','github.com'],
            capture_output=True,text=True,timeout=settings.github_cli_timeout_seconds,check=False,
        )
        authenticated=auth.returncode==0
        if not authenticated:
            detail=(auth.stderr or auth.stdout or 'GitHub CLI is not authenticated.').strip()[:500]
            return {'provider':'github_cli','configured':False,'installed':True,'authenticated':False,'model':settings.model_name,'detail':detail}

        token=subprocess.run(
            [executable,'auth','token','--hostname','github.com'],
            capture_output=True,text=True,timeout=settings.github_cli_timeout_seconds,check=False,
        )
        configured=token.returncode==0 and bool(token.stdout.strip())
        detail='GitHub CLI is authenticated.' if configured else ((token.stderr or token.stdout or 'Could not retrieve a GitHub token.').strip()[:500])
        return {'provider':'github_cli','configured':configured,'installed':True,'authenticated':True,'model':settings.model_name,'detail':detail}
    except subprocess.TimeoutExpired:
        return {'provider':'github_cli','configured':False,'installed':True,'authenticated':False,'model':settings.model_name,'detail':'GitHub CLI authentication check timed out.'}
    except OSError as ex:
        return {'provider':'github_cli','configured':False,'installed':True,'authenticated':False,'model':settings.model_name,'detail':str(ex)}


def github_cli_token() -> str:
    status=github_cli_status()
    if not status['configured']:
        raise RuntimeError(status['detail'])
    cli_path=status_cli_path(settings.github_cli_path)
    result=subprocess.run(
        [cli_path,'auth','token','--hostname','github.com'],
        capture_output=True,text=True,timeout=settings.github_cli_timeout_seconds,check=False,
    )
    if result.returncode!=0:
        raise RuntimeError((result.stderr or result.stdout or 'Could not retrieve a GitHub CLI token.').strip())
    token=result.stdout.strip()
    if not token:
        raise RuntimeError('GitHub CLI returned an empty authentication token.')
    return token


def status_cli_path(cli_path: str) -> str:
    return shutil.which(cli_path) or cli_path

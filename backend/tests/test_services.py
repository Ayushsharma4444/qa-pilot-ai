import tempfile, csv
from pathlib import Path
from app.services import parse_test_cases, validate_public_url, make_report, validate_confluence_url, generate_ai_text, github_cli_status
from types import SimpleNamespace
from openpyxl import load_workbook

def test_parse_csv():
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'cases.csv'; p.write_text('Test Case ID,Test Scenario,Expected Result\nTC-1,Home loads,Home page visible\n',encoding='utf-8')
        cases=parse_test_cases(str(p)); assert len(cases)==1 and cases[0]['case_id']=='TC-1'

def test_reject_localhost():
    try: validate_public_url('http://localhost:3000')
    except ValueError: return
    assert False, 'localhost should be rejected'

def test_screen_test_sheet_is_parsed_independently():
    with tempfile.TemporaryDirectory() as d:
        login_sheet=Path(d)/'login.csv'
        checkout_sheet=Path(d)/'checkout.csv'
        login_sheet.write_text('Test Case ID,Screen,Test Scenario,Expected Result\nLG-1,Login,Login loads,Login visible\n',encoding='utf-8')
        checkout_sheet.write_text('Test Case ID,Screen,Test Scenario,Expected Result\nCK-1,Checkout,Checkout loads,Checkout visible\n',encoding='utf-8')
        login_cases=parse_test_cases(str(login_sheet))
        checkout_cases=parse_test_cases(str(checkout_sheet))
        assert [case['case_id'] for case in login_cases]==['LG-1']
        assert [case['case_id'] for case in checkout_cases]==['CK-1']

def test_make_report_creates_xlsx():
    with tempfile.TemporaryDirectory() as d:
        output=Path(d)/'reports'/'test.xlsx'
        run=SimpleNamespace(id='run-1',status='completed',total=1,passed=1,failed=0,blocked=0)
        execution=SimpleNamespace(case_id='TC-1',screen_id='screen-1',scenario='Login loads',expected='Login visible',actual='Page loaded',status='PASS',failure_reason='',evidence_path='/storage/evidence/run-1/shot.png')
        make_report(run,[execution],str(output))
        assert output.exists()
        workbook=load_workbook(output,read_only=True)
        assert 'Summary' in workbook.sheetnames
        assert 'All Results' in workbook.sheetnames
        assert workbook['All Results'].max_row==2

def test_validate_confluence_url():
    assert validate_confluence_url('https://company.atlassian.net/wiki/spaces/QA/pages/123') == 'https://company.atlassian.net/wiki/spaces/QA/pages/123'
    assert validate_confluence_url(None) is None

def test_reject_invalid_confluence_url():
    try:
        validate_confluence_url('not-a-url')
    except ValueError:
        return
    assert False, 'invalid Confluence URL should be rejected'

def test_copilot_provider_mock_fallback(monkeypatch):
    from app import config
    monkeypatch.setattr(config.settings,'llm_provider','mock')
    result=generate_ai_text('Draft a login test summary')
    assert result['provider']=='mock'
    assert result['configured'] is False


def test_copilot_provider_requires_github_token(monkeypatch):
    from app import config
    monkeypatch.setattr(config.settings,'llm_provider','copilot')
    monkeypatch.setattr(config.settings,'github_token','')
    result=generate_ai_text('Draft a login test summary')
    assert result['provider']=='copilot'
    assert result['configured'] is False

def test_github_cli_status_when_not_installed(monkeypatch):
    monkeypatch.setattr('app.services.shutil.which',lambda _:'')
    result=github_cli_status()
    assert result['provider']=='github_cli'
    assert result['installed'] is False
    assert result['configured'] is False

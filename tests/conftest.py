# Ordinary regression tests use no private installed profile.
import pytest
from clearcam import dfm_focus,dfm_ui,dfm_company,dfm_clause_checks
@pytest.fixture(autouse=True)
def no_private_focus_profile(tmp_path,monkeypatch):
    monkeypatch.setattr(dfm_focus,"default_focus_profile",lambda:tmp_path/"focus-profile-absent.json")
    monkeypatch.setattr(dfm_ui,"default_catalog",lambda:tmp_path/"company-absent.json")
    monkeypatch.setattr(dfm_company,"default_catalog",lambda:tmp_path/"company-absent.json")
    monkeypatch.setattr(dfm_clause_checks,"default_clause_profile",lambda:tmp_path/"clause-absent.json")

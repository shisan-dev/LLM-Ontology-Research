"""Source checkout and installed wheel must use explicit, writable runtime paths."""
from pathlib import Path

from cq2linkml.config import get_paths


def test_checkout_paths_keep_existing_history_and_cache(tmp_path, monkeypatch):
    monkeypatch.delenv('CQ2LINKML_PROJECT_ROOT', raising=False)
    monkeypatch.delenv('CQ2LINKML_RESULTS_DIR', raising=False)
    monkeypatch.delenv('CQ2LINKML_CACHE_DIR', raising=False)
    package = tmp_path / 'repo/cq2linkml/cq2linkml'
    package.mkdir(parents=True)
    (package.parent.parent / 'pyproject.toml').write_text('[project]')
    paths = get_paths(package_dir=package)
    assert paths.project_root == tmp_path / 'repo'
    assert paths.results == tmp_path / 'repo/api-results'
    assert paths.cache == package.parent / '.cache'


def test_installed_paths_do_not_write_into_site_packages(tmp_path, monkeypatch):
    for name in ['CQ2LINKML_PROJECT_ROOT', 'CQ2LINKML_RESULTS_DIR', 'CQ2LINKML_CACHE_DIR']:
        monkeypatch.delenv(name, raising=False)
    package = tmp_path / 'env/lib/site-packages/cq2linkml'
    work = tmp_path / 'work'
    paths = get_paths(package_dir=package, working_dir=work)
    assert paths.results == work / 'api-results'
    assert paths.cache == work / '.cache/cq2linkml'
    assert paths.library_data == package / 'fixtures/library'


def test_runtime_locations_can_be_configured_without_changing_package(tmp_path, monkeypatch):
    monkeypatch.setenv('CQ2LINKML_PROJECT_ROOT', str(tmp_path / 'workspace'))
    monkeypatch.setenv('CQ2LINKML_RESULTS_DIR', str(tmp_path / 'history'))
    monkeypatch.setenv('CQ2LINKML_CACHE_DIR', str(tmp_path / 'cache'))
    paths = get_paths(package_dir=tmp_path / 'env/site-packages/cq2linkml')
    assert paths.project_root == tmp_path / 'workspace'
    assert paths.results == tmp_path / 'history'
    assert paths.cache == tmp_path / 'cache'

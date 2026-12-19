"""--report must never name another path option of the same command (#747).

Every leaf command runs through ``RecordingCommand.invoke``, which rejects a
``--report`` that is the same file as any other ``click.Path`` option before
the command body runs, so nothing is read, written or replaced.
"""
import os
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from autogis.adapters.cli import autogis
from autogis.adapters.cli import _shared


def _same_file(a, b):
    return _shared._same_file(a, b)


def _report_commands():
    found = []

    def walk(group, prefix):
        for name, cmd in sorted(group.commands.items()):
            if isinstance(cmd, click.Group):
                walk(cmd, [*prefix, name])
            elif any(p.name == "report" for p in cmd.params):
                found.append(([*prefix, name], cmd))

    walk(autogis, [])
    return found


def _cases():
    for words, cmd in _report_commands():
        for p in cmd.params:
            if p.name != "report" and isinstance(p.type, click.Path):
                yield pytest.param(words, cmd, p, id=f"{' '.join(words)}:{p.name}")


def _path_value(tmp_path, param):
    """An existing file (or folder, for a folder-only option) for ``param``."""
    target = tmp_path / f"{param.name}.txt"
    if not param.type.file_okay:
        target = tmp_path / param.name
        target.mkdir(exist_ok=True)
    elif not target.exists():
        target.write_text("source,bytes\n1,2\n", encoding="utf-8")
    return str(target)


def _value(tmp_path, param):
    if isinstance(param.type, click.Path):
        return _path_value(tmp_path, param)
    if isinstance(param.type, click.Choice):
        return param.type.choices[0]
    if type(param.type).__name__ == "IsoDate":
        return "2026-01-01"
    if isinstance(param.type, (click.types.FloatParamType, click.types.IntParamType)):
        return "1"
    return "x"


def _args(tmp_path, cmd, target):
    args = []
    for p in cmd.params:
        if p.name == "report" or not (p.required or p is target):
            continue
        value = _value(tmp_path, p)
        args += [value] if isinstance(p, click.Argument) else [p.opts[0], value]
    return args


def _run(monkeypatch, words, cmd, args):
    calls = []
    monkeypatch.setattr(cmd, "callback", lambda **kw: calls.append(kw))
    result = CliRunner().invoke(autogis, [*words, *args])
    return result, calls


@pytest.mark.parametrize("words, cmd, target", list(_cases()))
def test_report_naming_another_path_option_is_rejected_before_the_command_runs(
        tmp_path, monkeypatch, words, cmd, target):
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    args = _args(tmp_path, cmd, target)
    source = _path_value(tmp_path, target)
    before = sorted(tmp_path.rglob("*"))
    data = Path(source).read_bytes() if Path(source).is_file() else None

    # Control: a separate report reaches the command, so the args are valid.
    ok, calls = _run(monkeypatch, words, cmd, [*args, "--report", str(tmp_path / "qa.md")])
    assert ok.exit_code == 0 and len(calls) == 1, ok.output

    bad, calls = _run(monkeypatch, words, cmd, [*args, "--report", source])
    assert bad.exit_code == 1, bad.output
    what = "an input file" if target.type.exists else target.opts[0]
    assert f"--report must not overwrite {what}: {source}" in bad.output
    assert calls == []                                 # nothing ran
    assert sorted(tmp_path.rglob("*")) == before       # no partial output
    if data is not None:
        assert Path(source).read_bytes() == data       # source bytes unchanged


def test_export_civil3d_report_cannot_replace_its_points_csv(tmp_path, monkeypatch):
    """The #747 reproduction, end to end with the real command."""
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    monkeypatch.chdir(tmp_path)
    pts = tmp_path / "pts.csv"
    pts.write_bytes(b"location_id,x,y,z\nA,0,0,1\nB,1,0,2\n")
    data = pts.read_bytes()
    result = CliRunner().invoke(autogis, [
        "envmon", "export-civil3d", "--points", "pts.csv", "--crs", "EPSG:2256",
        "--out-dir", "o", "--units", "foot", "--report", "./pts.csv"])
    assert result.exit_code == 1, result.output
    assert "--report must not overwrite an input file: pts.csv" in result.output
    assert "PASS" not in result.output
    assert pts.read_bytes() == data
    assert not (tmp_path / "o").exists()


def test_report_naming_the_output_file_is_rejected_before_it_is_written(
        tmp_path, monkeypatch):
    """An output that doesn't exist yet: the same path, compared by name."""
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    monkeypatch.chdir(tmp_path)
    Path("coords.csv").write_text("location_id,x,y\nMW-1,0,0\n", encoding="utf-8")
    Path("results.csv").write_text(
        "location_id,sample_id,analyte,result_value,units\n"
        "MW-1,S1,Benzene,5,ug/L\n", encoding="utf-8")
    result = CliRunner().invoke(autogis, [
        "envmon", "export-geojson", "--results-csv", "results.csv",
        "--coords-csv", "coords.csv", "--output", "out.geojson",
        "--report", "sub/../out.geojson"])
    assert result.exit_code == 1, result.output
    assert "--report must not overwrite --output: out.geojson" in result.output
    assert sorted(os.listdir(tmp_path)) == ["coords.csv", "results.csv"]


def test_same_file_does_not_fold_what_the_os_keeps_apart(tmp_path):
    """#754: ß and ss are different names on every filesystem."""
    (tmp_path / "Strasse.json").write_text("{}", encoding="utf-8")
    assert not _same_file(tmp_path / "Straße.json", tmp_path / "Strasse.json")


def test_same_file_case_variant_follows_the_filesystem(tmp_path):
    """#754: a case variant is the same file only where the OS says so."""
    (tmp_path / "Data.json").write_text("{}", encoding="utf-8")
    folds = (tmp_path / "data.json").exists()   # case-insensitive volume
    assert _same_file(tmp_path / "data.json", tmp_path / "Data.json") is folds
    # Names only (neither exists): Windows folds case, POSIX doesn't.
    assert (_same_file(tmp_path / "New.json", tmp_path / "new.json")
            is (os.name == "nt"))


@pytest.mark.skipif(not hasattr(os, "link"), reason="no hard links")
def test_same_file_sees_a_hard_link(tmp_path):
    src = tmp_path / "a.csv"
    src.write_text("x\n", encoding="utf-8")
    try:
        os.link(src, tmp_path / "b.csv")
    except OSError:
        pytest.skip("filesystem has no hard links")
    assert _same_file(tmp_path / "b.csv", src)


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_same_file_survives_a_symlink_loop(tmp_path):
    loop = tmp_path / "loop"
    try:
        os.symlink(loop, loop)
    except OSError:
        pytest.skip("cannot create symlinks here")
    assert not _same_file(loop, tmp_path / "other.csv")   # no RuntimeError

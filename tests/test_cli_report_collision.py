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


def test_same_file_case_variants_that_both_exist_are_decided_by_file_id(tmp_path):
    """A case-sensitive folder can hold Data.json and data.json at once."""
    (tmp_path / "Data.json").write_text("{}", encoding="utf-8")
    lower = tmp_path / "data.json"
    if lower.exists():
        pytest.skip("case-insensitive volume")
    lower.write_text("[]", encoding="utf-8")
    assert not _same_file(lower, tmp_path / "Data.json")


def test_same_file_ignores_zero_file_ids(tmp_path, monkeypatch):
    """Some Windows shares report inode 0 for every file: names decide."""
    a, b = tmp_path / "pts.csv", tmp_path / "qa.md"
    a.write_text("x\n", encoding="utf-8")
    b.write_text("y\n", encoding="utf-8")
    fake = os.stat_result((0o100644, 0, 7, 1, 0, 0, 2, 0, 0, 0))   # st_ino 0
    monkeypatch.setattr(_shared, "_stat_or_none", lambda p, **kw: fake)
    assert not _same_file(a, b)
    assert _same_file(a, tmp_path / "x" / ".." / "pts.csv")


def test_unreadable_input_metadata_fails_closed(tmp_path, monkeypatch):
    """A stat error other than "missing" must not read as "not the same"."""
    src = tmp_path / "spec.yaml"
    src.write_text("a: 1\n", encoding="utf-8")
    real = _shared._stat_or_none

    def stat(path, **kw):
        if Path(path).name == "spec.yaml":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, **kw)

    monkeypatch.setattr(_shared, "_stat_or_none", stat)
    with pytest.raises(PermissionError):
        _same_file(tmp_path / "qa.md", src)
    with pytest.raises(click.ClickException, match="cannot write"):
        _shared._check_report_writable(str(tmp_path / "qa.md"), [str(src)])
    cmd = autogis.commands["envmon"].commands["export-civil3d"]
    assert "cannot write" in _shared._report_collision(
        cmd, {"points_csv": str(src), "report": str(tmp_path / "qa.md")})


def test_text_option_naming_an_existing_file_is_checked(tmp_path, monkeypatch):
    """--boundary-fc is text (a layer or a file); a file it names is guarded."""
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    shp = tmp_path / "boundary.shp"
    shp.write_bytes(b"shape")
    cmd = autogis.commands["envmon"].commands["draft-plume-boundary"]
    assert _shared._report_collision(
        cmd, {"boundary_fc": str(shp), "report": str(shp)}
    ) == f"--report must not overwrite --boundary-fc: {shp}"
    # a layer name that isn't a file is not compared
    assert _shared._report_collision(
        cmd, {"boundary_fc": "Site_Boundary", "report": "Site_Boundary"}) is None


def test_display_text_matching_an_existing_report_is_not_an_input(
        tmp_path, monkeypatch):
    """--title is only text: a title equal to an existing report path is fine."""
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    monkeypatch.chdir(tmp_path)
    Path("qa.md").write_text("old report\n", encoding="utf-8")
    cmd = autogis.commands["envmon"].commands["photos"].commands["log"]
    assert _shared._report_collision(cmd, {"title": "qa.md", "report": "qa.md"}) is None


def test_report_must_not_replace_the_run_history(tmp_path, monkeypatch):
    """The run appends to the history CSV, so --report must not truncate it."""
    history = tmp_path / "history.csv"
    history.write_text("run_id,tool_name\nold,earlier\n", encoding="utf-8")
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", str(history))
    monkeypatch.chdir(tmp_path)
    Path("pts.csv").write_bytes(b"location_id,x,y,z\nA,0,0,1\n")
    result = CliRunner().invoke(autogis, [
        "envmon", "export-civil3d", "--points", "pts.csv", "--crs", "EPSG:2256",
        "--out-dir", "o", "--units", "foot", "--report", str(history)])
    assert result.exit_code == 1, result.output
    assert "--report must not overwrite the run history" in result.output
    # still the history: the old row kept, the refusal appended
    assert history.read_text(encoding="utf-8").startswith(
        "run_id,tool_name\nold,earlier\n")
    assert not (tmp_path / "o").exists()
    # with recording off, the same path is just a report path
    monkeypatch.setenv("AUTOGIS_RUN_HISTORY", "off")
    cmd = autogis.commands["envmon"].commands["export-civil3d"]
    assert _shared._report_collision(cmd, {"report": str(history)}) is None

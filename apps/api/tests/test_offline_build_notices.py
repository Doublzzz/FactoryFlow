"""Synthetic package trees only: no runtime processes, database, or network."""

import importlib.util
import json
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def distribution(site, name, version):
    package = name.replace("-", "_")
    info = f"{package}-{version}.dist-info"
    contents = {
        f"{package}/__init__.py": "# synthetic dependency\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{info}/licenses/LICENSE": "Synthetic dependency license\n",
    }
    contents[f"{info}/RECORD"] = "".join(f"{name},,\n" for name in [*contents, f"{info}/RECORD"])
    for relative, content in contents.items():
        write(site / relative, content)


@pytest.fixture
def package_inputs(tmp_path, monkeypatch):
    builder = load_script("offline_build_notices", "build-offline-package.py")
    source = tmp_path / "sanitized-source"
    primary = tmp_path / "python"
    ocr = tmp_path / "ocr"
    pg = tmp_path / "external-postgresql"
    web = tmp_path / "external-web"
    notices = tmp_path / "reviewed-notices"
    for base in (primary, ocr):
        write(base / "python.exe", "synthetic executable")
        write(base / "pythonw.exe", "synthetic windowless executable")
        write(base / "Lib/os.py", "# synthetic standard library\n")
    distribution(primary / "Lib/site-packages", "tiny-runtime", "1.0")
    for name, version in (("rapidocr", "3.9.2"), ("onnxruntime", "1.30.0"), ("pillow", "12.1.1")):
        distribution(ocr / "Lib/site-packages", name, version)
    for directory in ("bin", "lib", "share"):
        write(pg / directory / "synthetic.txt", "synthetic PostgreSQL runtime")
    for name in ("server_license.txt", "commandlinetools_3rd_party_licenses.txt"):
        write(pg / name, "synthetic PostgreSQL notice: " + name)
    write(web / "index.html", "<title>Synthetic build</title>")
    write(notices / "README.md", "Synthetic reviewed third-party notices")
    write(notices / "inventory.json", '{"synthetic": true}')
    write(notices / "component/LICENSE.txt", "Synthetic component license")
    write(notices.parent / "unrelated-private.txt", "must not be copied")
    write(source / "LICENSE", "MIT License\nSynthetic project license fixture\n")
    write(source / "pyproject.toml", '[project]\ndependencies = ["tiny-runtime==1.0"]\n')
    write(source / "apps/api/src/factoryflow/__init__.py", "# synthetic application\n")
    write(source / "migrations/env.py", "# synthetic migration source\n")
    write(source / "alembic.ini", "[alembic]\n")
    write(source / "scripts/factory-local.py", "# synthetic entry point\n")
    write(source / "scripts/launch-offline.py", "# synthetic browser setup\n")
    write(source / "scripts/offline-setup.html", "<title>Synthetic setup</title>")
    write(source / "scripts/recover-offline.py", "# synthetic recovery entry point\n")
    write(source / "scripts/offline-recovery.html", "<title>Synthetic recovery</title>")
    shutil.copyfile(ROOT / "scripts/install-offline.py", source / "scripts/install-offline.py")
    write(source / "docs/FACTORY-OFFLINE-GUIDE.txt", "Synthetic guide")
    write(source / "docs/FACTORY-OFFLINE-GUIDE-en.txt", "Synthetic English guide")
    monkeypatch.setattr(builder, "ROOT", source)

    # Resource editing is covered by the explicit real-PE test; this fixture tests packaging only.
    def prepare_postgres(original, destination):
        shutil.copytree(original, destination)
        write(destination / "path-encoding.json", '{"synthetic_resource_boundary": true}')

    monkeypatch.setattr(builder, "prepare_postgres", prepare_postgres)
    monkeypatch.setattr(
        builder, "sys", SimpleNamespace(base_prefix=primary, prefix=primary, version="3.14.7")
    )
    return SimpleNamespace(
        builder=builder,
        source=source,
        primary=primary,
        ocr=ocr,
        pg=pg,
        web=web,
        notices=notices,
        output=tmp_path / "distribution",
    )


def build(inputs, **overrides):
    options = {
        "postgres_root": inputs.pg,
        "web_directory": inputs.web,
        "notices_directory": inputs.notices,
    }
    options.update(overrides)
    return inputs.builder.build(
        inputs.output, inputs.ocr, inputs.ocr / "Lib/site-packages", None, **options
    )


def test_archive_uses_the_same_file_set_as_the_manifest(package_inputs, monkeypatch):
    inputs = package_inputs
    original = Path.write_text

    def during_manifest(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == inputs.output / "app/bundle.json":
            # A parallel local probe must never add its derived files to the archive.
            write(inputs.output / "app/runtime/python/__pycache__/late.pyc", "synthetic")
            write(inputs.output / "data/late.txt", "synthetic")
        return result

    monkeypatch.setattr(Path, "write_text", during_manifest)
    receipt = build(inputs)
    assert (inputs.output / "data/late.txt").is_file()
    with zipfile.ZipFile(receipt["package"]) as bundle:
        assert "app/bundle.json" in bundle.namelist()
        assert "data/late.txt" not in bundle.namelist()
        assert not any("__pycache__" in name for name in bundle.namelist())


def test_notices_are_hashed_archived_and_installed(package_inputs, tmp_path):
    inputs = package_inputs
    receipt = build(inputs)
    app = inputs.output / "app"
    installer = load_script("offline_notice_installer", "install-offline.py")
    manifest = installer.verify(app)
    assert manifest["postgresql_path_encoding"] == "utf-8"
    assert "runtime/postgresql/path-encoding.json" in manifest["files"]
    assert (app / "third-party/postgresql/PROCESS-ENCODING.json").read_bytes() == (
        app / "runtime/postgresql/path-encoding.json"
    ).read_bytes()
    expected = {
        "LICENSE": inputs.source / "LICENSE",
        "scripts/launch-offline.py": inputs.source / "scripts/launch-offline.py",
        "scripts/offline-setup.html": inputs.source / "scripts/offline-setup.html",
        "scripts/install-offline.py": inputs.source / "scripts/install-offline.py",
        "third-party/README.md": inputs.notices / "README.md",
        "third-party/inventory.json": inputs.notices / "inventory.json",
        "third-party/component/LICENSE.txt": inputs.notices / "component/LICENSE.txt",
        "third-party/postgresql/server_license.txt": inputs.pg / "server_license.txt",
        "third-party/postgresql/commandlinetools_3rd_party_licenses.txt": (
            inputs.pg / "commandlinetools_3rd_party_licenses.txt"
        ),
    }
    for relative, source in expected.items():
        assert manifest["files"][relative] == inputs.builder.digest(source)
    assert (inputs.output / "LICENSE").read_bytes() == (app / "LICENSE").read_bytes()
    assert (inputs.output / "Read me.txt").read_text(encoding="utf-8") == "Synthetic English guide"
    assert "--language en" in (inputs.output / "Install.cmd").read_text(encoding="utf-8")
    for entry in [*inputs.output.glob("*.cmd"), *app.glob("*.cmd")]:
        assert " -I -B -X utf8 " in entry.read_text(encoding="utf-8")
    for name, action in (
        ("Start FactoryFlow", "start"),
        ("Stop FactoryFlow", "stop"),
        ("Back Up Data", "backup"),
        ("Restore Backup", "restore"),
        ("Check Status", "status"),
    ):
        entry = app / (name + ".cmd")
        assert f"{action} --language en" in entry.read_text(encoding="utf-8")
        assert entry.name in manifest["files"]
    assert not (app / "unrelated-private.txt").exists()
    assert not (app / "third-party/unrelated-private.txt").exists()
    assert (app / "apps/web/dist/index.html").read_bytes() == (
        inputs.web / "index.html"
    ).read_bytes()
    for runtime, package, version in (
        ("python", "tiny_runtime", "1.0"),
        ("ocr", "rapidocr", "3.9.2"),
        ("ocr", "onnxruntime", "1.30.0"),
        ("ocr", "pillow", "12.1.1"),
    ):
        relative = (
            f"runtime/{runtime}/Lib/site-packages/{package}-{version}.dist-info/licenses/LICENSE"
        )
        assert relative in manifest["files"]
    with zipfile.ZipFile(receipt["package"]) as archive:
        assert archive.read("LICENSE") == (inputs.source / "LICENSE").read_bytes()
        for relative, source in expected.items():
            assert archive.read("app/" + relative) == source.read_bytes()
    destination = tmp_path / "installed"
    installer.install(app, destination)
    installed = destination / "program" / receipt["build_id"]
    assert installer.verify(installed) == manifest
    for relative, source in expected.items():
        assert (installed / relative).read_bytes() == source.read_bytes()


@pytest.mark.parametrize(
    "relative",
    [
        "notices/README.md",
        "notices/inventory.json",
        "pg/server_license.txt",
        "pg/commandlinetools_3rd_party_licenses.txt",
        "source/LICENSE",
    ],
)
def test_missing_license_or_notice_fails_before_creating_output(package_inputs, relative):
    inputs = package_inputs
    owner, filename = relative.split("/", 1)
    (getattr(inputs, owner) / filename).unlink()
    with pytest.raises(ValueError, match="Required source file missing"):
        build(inputs)
    assert not inputs.output.exists()
    assert not inputs.output.with_suffix(".zip").exists()


@pytest.mark.parametrize("source", ["pg", "web", "notices", "ocr"])
def test_missing_source_directory_fails_before_creating_output(package_inputs, source):
    inputs = package_inputs
    shutil.rmtree(getattr(inputs, source))
    with pytest.raises(ValueError, match="Required source directory missing"):
        build(inputs)
    assert not inputs.output.exists()


def test_existing_zip_rejected_before_copying_app(package_inputs):
    inputs = package_inputs
    archive = inputs.output.with_suffix(".zip")
    archive.write_bytes(b"existing archive must survive")
    with pytest.raises(ValueError, match="ZIP already exists"):
        build(inputs)
    assert not inputs.output.exists()
    assert archive.read_bytes() == b"existing archive must survive"


def test_existing_build_receipt_rejected_without_overwriting(package_inputs):
    inputs = package_inputs
    receipt = inputs.output.parent / (inputs.output.name + "-build.json")
    receipt.write_bytes(b"existing receipt must survive")
    with pytest.raises(ValueError, match="build receipt already exists"):
        build(inputs)
    assert not inputs.output.exists()
    assert not inputs.output.with_suffix(".zip").exists()
    assert receipt.read_bytes() == b"existing receipt must survive"


@pytest.mark.parametrize("runtime", ["primary", "ocr"])
@pytest.mark.parametrize("failure", ["missing", "version", "record", "listed-file"])
def test_invalid_dependencies_fail_before_copying_runtime(package_inputs, runtime, failure):
    inputs = package_inputs
    site = getattr(inputs, runtime) / "Lib/site-packages"
    name, version = ("tiny_runtime", "1.0") if runtime == "primary" else ("rapidocr", "3.9.2")
    info = site / f"{name}-{version}.dist-info"
    if failure == "missing":
        shutil.rmtree(info)
        message = "Dependency not installed"
    elif failure == "version":
        write(info / "METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.0\n")
        message = "Pinned dependency mismatch"
    elif failure == "record":
        (info / "RECORD").unlink()
        message = "Dependency file inventory missing"
    else:
        (info / "licenses/LICENSE").unlink()
        message = "Dependency file missing"
    with pytest.raises(ValueError, match=message):
        build(inputs)
    assert not inputs.output.exists()
    assert not inputs.output.with_suffix(".zip").exists()
    assert not (inputs.output.parent / (inputs.output.name + "-build.json")).exists()


def test_non_mit_project_license_rejected_before_creating_output(package_inputs):
    inputs = package_inputs
    write(inputs.source / "LICENSE", "Synthetic incompatible license")
    with pytest.raises(ValueError, match="Project LICENSE must contain the MIT License"):
        build(inputs)
    assert not inputs.output.exists()


def test_existing_default_dependency_paths_still_work(package_inputs):
    inputs = package_inputs
    shutil.copytree(inputs.pg, inputs.source / ".tools/postgresql-18.6-4/pgsql")
    shutil.copytree(inputs.web, inputs.source / "apps/web/dist")
    receipt = build(inputs, postgres_root=None, web_directory=None)
    manifest = json.loads((inputs.output / "app/bundle.json").read_text(encoding="utf-8"))
    assert receipt["build_id"] == manifest["build_id"]


def test_notice_directory_is_required(package_inputs):
    inputs = package_inputs
    with pytest.raises(TypeError, match="notices_directory"):
        inputs.builder.build(inputs.output, inputs.ocr, inputs.ocr / "Lib/site-packages", None)
    assert not inputs.output.exists()


def test_source_built_postgresql_license_is_preserved(package_inputs):
    inputs = package_inputs
    for name in ("server_license.txt", "commandlinetools_3rd_party_licenses.txt"):
        (inputs.pg / name).unlink()
    write(inputs.pg / "COPYING", "Synthetic upstream PostgreSQL license")
    build(inputs)
    assert (inputs.output / "app/third-party/postgresql/COPYING").read_bytes() == (
        inputs.pg / "COPYING"
    ).read_bytes()


def add_opencv(inputs, monkeypatch, version="5.0.0.93"):
    site = inputs.ocr / "Lib/site-packages"
    distribution(site, "opencv-python", version)
    rapid_info = site / "rapidocr-3.9.2.dist-info/METADATA"
    rapid_info.write_text(rapid_info.read_text() + f"Requires-Dist: opencv-python=={version}\n")
    extras = {
        "cv2/cv2.pyd": "synthetic still-image library",
        "cv2/opencv_videoio_ffmpeg500_64.dll": "synthetic optional video library",
        "cv2/unrelated.dll": "synthetic unrelated library",
    }
    record = site / f"opencv_python-{version}.dist-info/RECORD"
    for relative, content in extras.items():
        write(site / relative, content)
    record.write_text(record.read_text() + "".join(f"{p},,\n" for p in extras))
    monkeypatch.setitem(
        inputs.builder.OCR_VIDEO_PLUGIN,
        "sha256",
        inputs.builder.digest(site / "cv2/opencv_videoio_ffmpeg500_64.dll"),
    )
    return site, record


def test_only_reviewed_optional_video_plugin_is_omitted(package_inputs, monkeypatch):
    inputs = package_inputs
    site, record = add_opencv(inputs, monkeypatch)
    input_record = record.read_bytes()
    receipt = build(inputs)
    app = inputs.output / "app"
    relative = "runtime/ocr/Lib/site-packages/cv2/opencv_videoio_ffmpeg500_64.dll"
    assert not (app / relative).exists()
    assert record.read_bytes() == input_record
    assert (site / "cv2/opencv_videoio_ffmpeg500_64.dll").is_file()
    output_site = app / "runtime/ocr/Lib/site-packages"
    assert "opencv_videoio_ffmpeg" not in (output_site / record.relative_to(site)).read_text()
    for name in (
        "cv2/cv2.pyd",
        "cv2/unrelated.dll",
        "opencv_python-5.0.0.93.dist-info/licenses/LICENSE",
    ):
        assert (output_site / name).read_bytes() == (site / name).read_bytes()
    manifest = json.loads((app / "bundle.json").read_text())
    assert relative not in manifest["files"]
    assert manifest["omitted_optional_components"] == [inputs.builder.OCR_VIDEO_PLUGIN]
    with zipfile.ZipFile(receipt["package"]) as archive:
        assert "app/" + relative not in archive.namelist()


@pytest.mark.parametrize("failure", ["changed-bytes", "unreviewed-version"])
def test_unreviewed_opencv_omission_fails_before_output(package_inputs, monkeypatch, failure):
    inputs = package_inputs
    version = "5.0.0.93" if failure == "changed-bytes" else "5.0.0.94"
    site, _ = add_opencv(inputs, monkeypatch, version)
    if failure == "changed-bytes":
        (site / "cv2/opencv_videoio_ffmpeg500_64.dll").write_text("changed input")
    with pytest.raises(ValueError, match="OpenCV video"):
        build(inputs)
    assert not inputs.output.exists()


def test_dotted_version_is_preserved_in_archive_name(package_inputs):
    inputs = package_inputs
    inputs.output = inputs.output.with_name("FactoryFlow-v0.1.0-preview.1")
    receipt = build(inputs)
    assert Path(receipt["package"]).name == "FactoryFlow-v0.1.0-preview.1.zip"


def test_combined_bundle_keeps_mcp_isolated_and_all_entries_bind_portable_data(package_inputs):
    inputs = package_inputs
    mcp = inputs.source.parent / "mcp-python"
    write(mcp / "python.exe", "synthetic MCP executable")
    write(mcp / "pythonw.exe", "synthetic MCP windowless executable")
    write(mcp / "Lib/os.py", "# synthetic standard library\n")
    distribution(mcp / "Lib/site-packages", "tiny-mcp", "2.0")
    write(inputs.source / "apps/mcp/pyproject.toml", '[project]\ndependencies=["tiny-mcp==2.0"]\n')
    write(inputs.source / "apps/mcp/src/factoryflow_mcp/__init__.py", "# synthetic MCP\n")
    for name in ("portable-ai.py", "portable-ai.html", "launch-mcp.py"):
        write(inputs.source / "scripts" / name, "synthetic portable entry")
    intake_entry = ROOT / "scripts/receive-order-original.cmd"
    shutil.copyfile(intake_entry, inputs.source / "scripts" / intake_entry.name)
    for language in ("", "-en"):
        write(inputs.source / f"docs/PORTABLE-AI-GUIDE{language}.txt", "synthetic portable guide")
    receipt = build(inputs, mcp_base=mcp, mcp_site=mcp / "Lib/site-packages")
    app = inputs.output / "app"
    manifest = json.loads((app / "bundle.json").read_text())
    assert manifest["mcp_dependencies"] == {"tiny-mcp": "2.0"}
    assert manifest["portable_data"] == "../data"
    assert (app / "runtime/mcp/Lib/site-packages/tiny_mcp/__init__.py").exists()
    assert not (app / "runtime/python/Lib/site-packages/tiny_mcp").exists()
    assert not (inputs.output / "安装.cmd").exists()
    assert not (inputs.output / "Install.cmd").exists()
    assert (inputs.output / "收订单原件.cmd").read_bytes() == intake_entry.read_bytes()
    for entry in app.glob("*.cmd"):
        content = entry.read_text(encoding="utf-8")
        assert 'for %%I in ("%~dp0..\\data") do set "FF_PORTABLE_DATA=%%~fI"' in content
        assert '--data-root "%FF_PORTABLE_DATA%"' in content
    for entry in inputs.output.glob("*.cmd"):
        if entry.name != "Install Runtime.cmd":
            assert '--data-root "%~dp0data"' in entry.read_text(encoding="utf-8")
    assert "scripts/launch-mcp.py" in manifest["files"]
    assert "third-party/mcp/inventory.json" in manifest["files"]
    with zipfile.ZipFile(receipt["package"]) as archive:
        assert not any(name.startswith("data/") for name in archive.namelist())

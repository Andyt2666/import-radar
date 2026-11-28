"""Dependency manifest parsers (pyproject.toml, requirements.txt, environment.yml) and import auditor."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from .models import DependencyAudit, ManifestSpec, ModuleNode

# Curated PyPI / Conda distribution -> Python top-level import module mapping.
# Keys must be PEP 503 normalized (lowercase, dashes).
DEFAULT_PACKAGE_MODULES: dict[str, tuple[str, ...]] = {
    "abseil-py": ("absl",),
    "absl-py": ("absl",),
    "attrs": ("attr", "attrs"),
    "beautifulsoup4": ("bs4",),
    "biopython": ("Bio",),
    "bleach": ("bleach",),
    "boto3": ("boto3",),
    "botocore": ("botocore",),
    "cattrs": ("cattrs",),
    "chardet": ("chardet",),
    "charset-normalizer": ("charset_normalizer",),
    "click": ("click",),
    "colorama": ("colorama",),
    "cryptography": ("cryptography",),
    "cython": ("Cython", "cython"),
    "dnspython": ("dns",),
    "docker": ("docker",),
    "docstring-parser": ("docstring_parser",),
    "faiss-cpu": ("faiss",),
    "faiss-gpu": ("faiss",),
    "fastapi": ("fastapi",),
    "flask": ("flask",),
    "fonttools": ("fontTools",),
    "gitpython": ("git",),
    "google-auth": ("google",),
    "google-cloud-storage": ("google",),
    "grpcio": ("grpc",),
    "httpx": ("httpx",),
    "importlib-metadata": ("importlib_metadata",),
    "ipython": ("IPython",),
    "jinja2": ("jinja2",),
    "joblib": ("joblib",),
    "jsonschema": ("jsonschema",),
    "jupyterlab": ("jupyterlab",),
    "langchain-core": ("langchain_core",),
    "lxml": ("lxml",),
    "markupsafe": ("markupsafe",),
    "matplotlib": ("matplotlib", "pylab"),
    "more-itertools": ("more_itertools",),
    "msgpack": ("msgpack",),
    "mypy": ("mypy",),
    "mysqlclient": ("MySQLdb",),
    "networkx": ("networkx",),
    "numpy": ("numpy",),
    "omegaconf": ("omegaconf",),
    "openai": ("openai",),
    "opencv-contrib-python": ("cv2",),
    "opencv-python": ("cv2",),
    "opencv-python-headless": ("cv2",),
    "openpyxl": ("openpyxl",),
    "orjson": ("orjson",),
    "packaging": ("packaging",),
    "pandas": ("pandas",),
    "pillow": ("PIL",),
    "pip": ("pip",),
    "plotly": ("plotly",),
    "pluggy": ("pluggy",),
    "polars": ("polars",),
    "protobuf": ("google",),
    "psycopg": ("psycopg",),
    "psycopg2": ("psycopg2",),
    "psycopg2-binary": ("psycopg2",),
    "pyarrow": ("pyarrow",),
    "pycodestyle": ("pycodestyle",),
    "pycryptodome": ("Crypto",),
    "pycryptodomex": ("Cryptodome",),
    "pydantic": ("pydantic",),
    "pydantic-settings": ("pydantic_settings",),
    "pyflakes": ("pyflakes",),
    "pygments": ("pygments",),
    "pyjwt": ("jwt",),
    "pymongo": ("pymongo", "bson", "gridfs"),
    "pymupdf": ("fitz",),
    "pyopenssl": ("OpenSSL",),
    "pypdf": ("pypdf",),
    "pyqt5": ("PyQt5",),
    "pyqt6": ("PyQt6",),
    "pyside6": ("PySide6",),
    "pytest": ("pytest",),
    "pytest-asyncio": ("pytest_asyncio",),
    "pytest-cov": ("pytest_cov",),
    "python-dateutil": ("dateutil",),
    "python-docx": ("docx",),
    "python-dotenv": ("dotenv",),
    "python-jose": ("jose",),
    "python-magic": ("magic",),
    "python-multipart": ("multipart",),
    "python-pptx": ("pptx",),
    "pytz": ("pytz",),
    "pywin32": ("win32api", "win32com", "win32con", "pywintypes"),
    "pyyaml": ("yaml",),
    "pyzmq": ("zmq",),
    "redis": ("redis",),
    "regex": ("regex",),
    "requests": ("requests",),
    "rich": ("rich",),
    "ruff": ("ruff",),
    "scikit-image": ("skimage",),
    "scikit-learn": ("sklearn",),
    "scipy": ("scipy",),
    "seaborn": ("seaborn",),
    "selenium": ("selenium",),
    "sentence-transformers": ("sentence_transformers",),
    "setuptools": ("setuptools", "pkg_resources"),
    "shapely": ("shapely",),
    "six": ("six",),
    "sqlalchemy": ("sqlalchemy",),
    "starlette": ("starlette",),
    "streamlit": ("streamlit",),
    "sympy": ("sympy",),
    "tabulate": ("tabulate",),
    "tenacity": ("tenacity",),
    "tensorboard": ("tensorboard",),
    "tensorflow": ("tensorflow",),
    "toml": ("toml",),
    "tomli": ("tomli",),
    "tomli-w": ("tomli_w",),
    "torch": ("torch",),
    "torchvision": ("torchvision",),
    "tqdm": ("tqdm",),
    "transformers": ("transformers",),
    "typer": ("typer",),
    "typing-extensions": ("typing_extensions",),
    "ujson": ("ujson",),
    "umap-learn": ("umap",),
    "urllib3": ("urllib3",),
    "uvicorn": ("uvicorn",),
    "watchdog": ("watchdog",),
    "websockets": ("websockets",),
    "werkzeug": ("werkzeug",),
    "wheel": ("wheel",),
    "xgboost": ("xgboost",),
    "xlrd": ("xlrd",),
    "xlsxwriter": ("xlsxwriter",),
    "yarl": ("yarl",),
}

_DEV_GROUP_HINTS = {"dev", "test", "tests", "testing", "lint", "docs", "typing", "ci", "qa"}
_META_PACKAGES = {"python", "pip", "wheel", "setuptools"}


def normalize_pkg_name(name: str) -> str:
    """Normalize a PyPI/Conda package name per PEP 503."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _extract_req_name(line: str) -> str | None:
    """Extract the package name from a PEP 508 / pip requirement line."""
    clean = line.split("#", 1)[0].strip()
    if not clean:
        return None
    if clean.startswith(("-", "--")):
        # Check for #egg=<name> in editable/vcs lines
        egg_match = re.search(r"#egg=([A-Za-z0-9_.\-]+)", line)
        if egg_match:
            return normalize_pkg_name(egg_match.group(1))
        return None
    # Strip environment marker
    clean = clean.split(";", 1)[0].strip()
    # Handle PEP 508 direct URL: pkg @ https://...
    if " @ " in clean:
        clean = clean.split(" @ ", 1)[0].strip()
    # Strip extras [extra1,extra2] and version operators
    match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)", clean)
    if not match:
        return None
    return normalize_pkg_name(match.group(1))


def _parse_requirements_file(
    req_path: Path, visited: set[Path] | None = None
) -> list[str]:
    """Parse a requirements*.txt file, following `-r` includes safely."""
    seen = visited if visited is not None else set()
    resolved = req_path.resolve()
    if resolved in seen or not resolved.is_file():
        return []
    seen.add(resolved)

    packages: list[str] = []
    for raw_line in resolved.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("-r ", "--requirement ")):
            sub_rel = stripped.split(None, 1)[1].strip()
            packages.extend(_parse_requirements_file(resolved.parent / sub_rel, seen))
            continue
        pkg = _extract_req_name(stripped)
        if pkg and pkg not in _META_PACKAGES:
            packages.append(pkg)
    return packages


def _parse_environment_yml(yml_path: Path) -> tuple[list[str], list[str]]:
    """Minimal stdlib-only parser for Conda `environment.yml` dependencies."""
    runtime: list[str] = []
    in_deps = False
    in_pip = False
    deps_indent = -1
    pip_indent = -1

    for raw_line in yml_path.read_text(encoding="utf-8", errors="replace").splitlines():
        no_comment = raw_line.split("#", 1)[0].rstrip()
        if not no_comment.strip():
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        stripped = no_comment.strip()

        if re.match(r"^dependencies\s*:", stripped):
            in_deps = True
            in_pip = False
            deps_indent = indent
            continue

        if in_deps and not stripped.startswith("-") and indent <= deps_indent:
            in_deps = False
            in_pip = False
            continue

        if not in_deps:
            continue

        if stripped.startswith("-"):
            item = stripped[1:].strip().strip("'\"")
            if re.match(r"^pip\s*:$", item):
                in_pip = True
                pip_indent = indent
                continue
            if in_pip and indent > pip_indent:
                pkg = _extract_req_name(item)
                if pkg and pkg not in _META_PACKAGES:
                    runtime.append(pkg)
            else:
                in_pip = False
                # Conda spec: [channel::]name[=ver | >=ver | <ver | !=ver]
                if "::" in item:
                    item = item.split("::", 1)[1]
                match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)", item)
                if match:
                    pkg = normalize_pkg_name(match.group(1))
                    if pkg not in _META_PACKAGES:
                        runtime.append(pkg)
    return runtime, []


def _add_pkg(target: dict[str, list[str]], pkg: str, source: str) -> None:
    if pkg in _META_PACKAGES:
        return
    bucket = target.setdefault(pkg, [])
    if source not in bucket:
        bucket.append(source)


def parse_manifests(root_dir: str | Path) -> ManifestSpec:
    """Parse pyproject.toml, requirements*.txt, and environment.yml in `root_dir`."""
    root = Path(root_dir).resolve()
    spec = ManifestSpec()

    # 1. pyproject.toml
    pyproject_path = root / "pyproject.toml"
    if pyproject_path.is_file():
        spec.sources.append("pyproject.toml")
        try:
            data = tomllib.loads(pyproject_path.read_text(encoding="utf-8", errors="replace"))
        except tomllib.TOMLDecodeError:
            data = {}

        project = data.get("project", {})
        if isinstance(project, dict):
            proj_name = project.get("name")
            if isinstance(proj_name, str) and proj_name.strip():
                norm = normalize_pkg_name(proj_name)
                spec.project_names.add(norm)
                spec.project_names.add(norm.replace("-", "_"))

            for dep in project.get("dependencies", []) or []:
                if isinstance(dep, str):
                    pkg = _extract_req_name(dep)
                    if pkg:
                        _add_pkg(spec.runtime_packages, pkg, "pyproject.toml [project.dependencies]")

            opt_deps = project.get("optional-dependencies", {}) or {}
            if isinstance(opt_deps, dict):
                for group_name, deps in opt_deps.items():
                    if not isinstance(deps, list):
                        continue
                    is_dev = normalize_pkg_name(str(group_name)) in _DEV_GROUP_HINTS
                    target_map = spec.dev_packages if is_dev else spec.runtime_packages
                    for dep in deps:
                        if isinstance(dep, str):
                            pkg = _extract_req_name(dep)
                            if pkg:
                                _add_pkg(target_map, pkg, f"pyproject.toml [optional:{group_name}]")

        # PEP 735 dependency-groups
        dep_groups = data.get("dependency-groups", {}) or {}
        if isinstance(dep_groups, dict):
            for group_name, deps in dep_groups.items():
                if not isinstance(deps, list):
                    continue
                for dep in deps:
                    if isinstance(dep, str):
                        pkg = _extract_req_name(dep)
                        if pkg:
                            _add_pkg(spec.dev_packages, pkg, f"pyproject.toml [dependency-groups:{group_name}]")

        # Poetry support
        poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
        if isinstance(poetry, dict):
            p_name = poetry.get("name")
            if isinstance(p_name, str) and p_name.strip():
                norm = normalize_pkg_name(p_name)
                spec.project_names.add(norm)
                spec.project_names.add(norm.replace("-", "_"))
            for pkg_key in (poetry.get("dependencies", {}) or {}):
                pkg = normalize_pkg_name(str(pkg_key))
                _add_pkg(spec.runtime_packages, pkg, "pyproject.toml [tool.poetry.dependencies]")
            for pkg_key in (poetry.get("dev-dependencies", {}) or {}):
                pkg = normalize_pkg_name(str(pkg_key))
                _add_pkg(spec.dev_packages, pkg, "pyproject.toml [tool.poetry.dev-dependencies]")
            groups = poetry.get("group", {}) or {}
            if isinstance(groups, dict):
                for gname, gdata in groups.items():
                    if not isinstance(gdata, dict):
                        continue
                    is_dev = normalize_pkg_name(str(gname)) in _DEV_GROUP_HINTS
                    target_map = spec.dev_packages if is_dev else spec.runtime_packages
                    for pkg_key in (gdata.get("dependencies", {}) or {}):
                        pkg = normalize_pkg_name(str(pkg_key))
                        _add_pkg(target_map, pkg, f"pyproject.toml [poetry.group.{gname}]")

    # 2. requirements*.txt
    req_candidates = sorted(
        list(root.glob("requirements*.txt"))
        + list(root.glob("*requirements*.txt"))
        + (list((root / "requirements").glob("*.txt")) if (root / "requirements").is_dir() else [])
    )
    seen_req_paths: set[Path] = set()
    for req_file in req_candidates:
        resolved = req_file.resolve()
        if resolved in seen_req_paths or not resolved.is_file():
            continue
        seen_req_paths.add(resolved)
        rel_name = str(req_file.relative_to(root)).replace("\\", "/")
        spec.sources.append(rel_name)
        is_dev = any(hint in rel_name.lower() for hint in _DEV_GROUP_HINTS)
        target_map = spec.dev_packages if is_dev else spec.runtime_packages
        for pkg in _parse_requirements_file(resolved):
            _add_pkg(target_map, pkg, rel_name)

    # 3. environment.yml / environment.yaml
    for env_name in ("environment.yml", "environment.yaml"):
        env_path = root / env_name
        if env_path.is_file():
            spec.sources.append(env_name)
            rt_pkgs, dev_pkgs = _parse_environment_yml(env_path)
            for pkg in rt_pkgs:
                _add_pkg(spec.runtime_packages, pkg, env_name)
            for pkg in dev_pkgs:
                _add_pkg(spec.dev_packages, pkg, env_name)

    return spec


def _build_module_lookup(custom_map: dict[str, list[str]] | None = None) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (pkg_to_modules, module_to_pkgs) lookup dictionaries."""
    pkg_to_mods: dict[str, set[str]] = {}
    mod_to_pkgs: dict[str, set[str]] = {}

    for pkg, mods in DEFAULT_PACKAGE_MODULES.items():
        npkg = normalize_pkg_name(pkg)
        pkg_to_mods.setdefault(npkg, set()).update(mods)
        for m in mods:
            mod_to_pkgs.setdefault(m.lower(), set()).add(npkg)

    if custom_map:
        for pkg, mods in custom_map.items():
            npkg = normalize_pkg_name(pkg)
            pkg_to_mods.setdefault(npkg, set()).update(mods)
            for m in mods:
                mod_to_pkgs.setdefault(m.lower(), set()).add(npkg)

    return pkg_to_mods, mod_to_pkgs


def _package_matches_import(pkg: str, imported_top: str, pkg_to_mods: dict[str, set[str]]) -> bool:
    """Check whether a declared package `pkg` satisfies import top-level `imported_top`."""
    norm_pkg = normalize_pkg_name(pkg)
    norm_imp = imported_top.lower()
    if norm_pkg.replace("-", "_") == norm_imp or norm_pkg.replace("-", "") == norm_imp:
        return True
    known_mods = pkg_to_mods.get(norm_pkg, set())
    return any(m.lower() == norm_imp for m in known_mods)


def audit_dependencies(
    modules: dict[str, ModuleNode],
    manifest: ManifestSpec,
    custom_package_map: dict[str, list[str]] | None = None,
    ignore_unused: set[str] | None = None,
) -> DependencyAudit:
    """Compare third-party imports in AST against declared runtime/dev dependencies."""
    pkg_to_mods, _ = _build_module_lookup(custom_package_map)
    ignored = {normalize_pkg_name(p) for p in (ignore_unused or set())}

    runtime_imports: dict[str, list[str]] = {}
    test_imports: dict[str, list[str]] = {}

    for mod_name, node in modules.items():
        for imp in node.imports:
            if imp.category != "third_party" or not imp.top_level:
                continue
            top = imp.top_level
            # Skip self-package references declared in pyproject.toml
            if normalize_pkg_name(top) in manifest.project_names or top.lower() in manifest.project_names:
                continue
            bucket = test_imports if node.is_test else runtime_imports
            locs = bucket.setdefault(top, [])
            loc = f"{node.rel_path}:{imp.lineno}"
            if loc not in locs:
                locs.append(loc)

    audit = DependencyAudit(
        manifests_found=list(manifest.sources),
        used_runtime_packages=set(runtime_imports.keys()),
        used_test_packages=set(test_imports.keys()),
    )

    if not manifest.sources:
        return audit

    all_runtime_pkgs = set(manifest.runtime_packages.keys())
    all_dev_pkgs = set(manifest.dev_packages.keys())

    # Check runtime third-party imports against declared runtime & dev packages
    for imp_top, locs in runtime_imports.items():
        matched_runtime = any(_package_matches_import(p, imp_top, pkg_to_mods) for p in all_runtime_pkgs)
        matched_dev = any(_package_matches_import(p, imp_top, pkg_to_mods) for p in all_dev_pkgs)
        if not matched_runtime and not matched_dev:
            audit.phantom_dependencies[imp_top] = locs
        elif not matched_runtime and matched_dev:
            audit.dev_leaks_in_runtime[imp_top] = locs

    # Check declared runtime dependencies that are never imported anywhere (runtime or test)
    all_used_tops = set(runtime_imports.keys()) | set(test_imports.keys())
    for pkg, sources in manifest.runtime_packages.items():
        if pkg in ignored:
            continue
        if not any(_package_matches_import(pkg, imp_top, pkg_to_mods) for imp_top in all_used_tops):
            audit.unused_runtime_dependencies[pkg] = sources

    return audit

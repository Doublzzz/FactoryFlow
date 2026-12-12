# Windows preview distribution

**2026-12-12 source boundary.** The downloadable preview.3 application has not changed. The current schema through `0022_receivables`, paired chat orders, daily briefings and reply review require matching source components. The portable instructions describe a separate build mode. No new Windows archive, installer, second-machine acceptance or in-place upgrade ships with this source change.

For each tagged Windows release, its application-source attachment corresponds to that Windows package. Later source commits can contain features absent from an existing ZIP. The later MCP, portable-integration, original-intake and statement-text-check source additions and their separate dependencies are not included in preview.3. The source contains no runtime accounts, databases, installed toolchains or old Git history. The prepared release is a developer preview; clean-machine Windows and factory acceptance remain separate.

The preview.3 source is integrated on the existing public history, without importing private development history, runtime records or machine paths. It preserves the public login-only UI and MIT metadata. The public Windows package reuses the verified delivered runtime and migrations, synchronizes four formatting-only backend differences to the public source after Python AST-equivalence checks, replaces the frontend with a build of this public source, and records its own build ID. The delivered `b4e2d4b6ea86c4b2` remains a separate artifact; previous local acceptance is not automatically acceptance of this repackaged ZIP.

PostgreSQL executables contain a process UTF-8 manifest prepared by `scripts/prepare-postgres-utf8.py`. The recorded executable code sections and other resources remain unchanged; this does not modify Windows global language settings. Windows 10 1903+ / Windows 11 x64 is required.

Public command files are regenerated from the existing public builder: the default data home is `%LOCALAPPDATA%\FactoryFlow\data`, and the English start command passes `--language en`. First setup uses terminal prompts; the optional Chinese web-setup helper is not the default public entry. Delivered machine-specific data paths are not shipped.

## Runtime inputs

- Windows CPython 3.14.7 and the locked project Python packages.
- PostgreSQL 18.6 built from the official source with MSVC x64, NLS disabled and zlib 1.3.1 linked statically. ICU, SSL and optional server integrations are disabled. FactoryFlow uses a loopback-only database, UTF8 / locale C and SCRAM authentication. Database command-line diagnostics are English; the application language switch is unchanged.
- The separately prepared RapidOCR 3.9.2 / ONNX Runtime 1.30.0 / Pillow 12.1.1 environment and the three hash-pinned models. opencv-python 5.0.0.93 is retained except its unused FFmpeg video plugin. The builder checks that plugin's original SHA-256 before omitting exactly that file and its output RECORD entry. All other image/OCR libraries and upstream notices remain.
- Web assets compiled from this source snapshot and the complete package-level third-party notices/inventory.

The EDB gettext/iconv/winpthread libraries and the FFmpeg video plugin are not distributed in this preview. Their previous provenance gaps therefore do not block this replacement package. This does not change obligations for the libraries that remain.

## Build

The third-party source attachment includes exact PostgreSQL/zlib archives, SHA-256/source URLs and the native build recipe. Build tools are developer prerequisites; they are not installed on the target factory computer. Source for psycopg, Shapely/GEOS and the pinned GEOS Windows build recipe, certifi and tqdm is provided in the same attachment.

Build the frontend into a new external directory. Assemble the retained license texts, inventory and build notes in a separate notices directory containing README.md and inventory.json. Then run:

```powershell
python scripts/build-offline-package.py --output <new-external-directory> --ocr-base <ocr-python-runtime> --ocr-site <ocr-site-packages> --postgres-root <built-postgres-install> --web-directory <web-build-directory> --notices-directory <reviewed-notice-directory>
```

The PostgreSQL root must contain bin/lib/share and the upstream COPYING file. The builder also supports the old EDB layout for private local verification; using that layout requires its own distribution review and is not the prepared public runtime. The builder checks inputs before copying and rejects existing output directories, ZIPs and build receipts. It records retained files and the single omitted plugin in bundle.json. It does not perform a legal review. Keep the source attachment, notices and checksums alongside the Windows download.

## Verification and limits

Extract the ZIP to a new directory. Read the original Microsoft runtime conditions before running the bundled Python with `-I -X utf8 install.py --destination <new-directory> --no-shortcuts --accept-third-party-terms`. That flag is for explicit automated acceptance; interactive installation displays the original text and requires Y. Refusal or EOF makes no installation or shortcut.

For English, use `Install.cmd` interactively or add `--language en` to the command above. `Read me.txt` describes English setup and daily operation. Chinese entry points and `使用说明.txt` remain available. See [verification](VERIFICATION.md) for the candidate build's actual installation checks, runtime comparison and remaining limits.

Run `scripts/verify-offline-package.py --app <installed-program> --root <new-synthetic-check-directory>` using only the installed Python. It checks first setup, order/delivery/statement/Excel, packaged OCR, restart and backup/restore. Use new synthetic directories only. Keep passwords, private runtime config, logs and databases outside release artifacts.

The FFmpeg omission is additionally checked with cold independent runtimes on PNG, JPEG and a two-page PDF. All result fields, including text, geometry, previews and CPU/model metadata, must agree before and after. This establishes the tested still-image/PDF behavior, not video support or real-document OCR accuracy.

Check source/application/web equality, archive membership and CRC, hashes, third-party source records and absence of private data. The release notes describe the actual executed checks. No local check establishes clean Windows installation, native Excel pagination, physical printing or factory acceptance. This preview supports a new data directory; it does not offer an in-place upgrade of an existing business database.

LGPL libraries remain replaceable. Rebuild the package and its integrity manifest after changing them; the manifest is not a restriction on modification or debugging. FactoryFlow's MIT license does not replace third-party terms.

## Portable FF + MCP build mode (2026-11-17 source)

This source adds an opt-in portable mode to `scripts/build-offline-package.py`. Supply **both** `--mcp-base` (a prepared Windows Python runtime root) and `--mcp-site` (its locked MCP site-packages directory), in addition to the existing required `--output`, `--ocr-base`, `--ocr-site` and `--notices-directory` inputs. A separate prepared PostgreSQL runtime can be selected with `--postgres-root`. Output must be a new directory outside the repository. This is a builder for prepared, reviewed runtime inputs, not a command that downloads or installs those inputs automatically. Omitting the MCP pair keeps the existing non-MCP build mode.

The MCP runtime is separate from the core runtime; the builder resolves the component's locked dependency closure and preserves its metadata/license files and a separate inventory. Build frontend assets from the intended source before assembly. Review all runtime/source notices and keep required third-party source materials with the distribution. The component lockfile is `apps/mcp/uv.lock`; it does not replace the core or OCR inputs.

Portable output places program files under `app` and private state under `data`. `Start FactoryFlow.cmd` / `启动 FF.cmd` starts this copy; `Configure AI and MCP.cmd` / `配置 AI 与 MCP.cmd` opens its local configuration page. Configure a viewer for seven read tools, or explicitly enable the separate synthetic original-intake connector. A clean package contains no business account, order or key. No development-tool install is needed on the target machine. Refer to the [English portable guide](PORTABLE-AI-GUIDE-en.txt) / [中文便携说明](PORTABLE-AI-GUIDE.txt) for setup, stopping, backup/restore and client configuration.

This documents source capability and matching development evidence only. The existing preview.3 download remains unchanged; the new portable binary is pending second-machine acceptance and is not a new public release. Earlier preview.3 installer/default-directory details above describe that earlier binary, not the portable entries.

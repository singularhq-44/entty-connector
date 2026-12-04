# ENTTY Connector

Two ways to connect a model on your own computer to ENTTY. Both need Ollama or
the LM Studio local server running with a chat model, and your computer on.

| | One command | Windows app |
|---|---|---|
| Works on | Windows, Mac, Linux | Windows |
| What you run | [`entty-connect.py`](entty-connect.py), one readable file, Python 3.10 or newer | The ENTTY Connector app |
| After connecting | Runs in the background and starts again when you sign in | Runs in its window |

## One command

In ENTTY choose **My Own Model → Model on My Computer**, select **Get pairing
code**, and paste the line shown there into your terminal. It looks like this.

Windows (PowerShell):

```powershell
curl.exe -fsSL https://theentty.com/entty-connect.py -o entty-connect.py; python entty-connect.py YOUR-CODE
```

Mac or Linux:

```sh
curl -fsSL https://theentty.com/entty-connect.py -o entty-connect.py && python3 entty-connect.py YOUR-CODE
```

See it with `python3 entty-connect.py status`. Stop it and delete everything it
saved with `python3 entty-connect.py remove` (use `python` on Windows). For a
Sentient, add `--name sentient` to each command.

`entty-connect.py` is built from `transport.py`, `storage.py`, `session.py` and
the command line code at the end of the file.

## Windows app

1. Open the Windows installer from https://theentty.com.
   Follow the installer and open **ENTTY Connector** from the Start menu.
   You can choose to open it automatically whenever you sign in to Windows.
2. Make sure Ollama is open, or open LM Studio and start its local server in
   the Developer tab. Have a downloaded chat model ready. The Connector scans
   the default local server addresses and lists available models automatically.
3. In the ENTTY setup being tested, save the Twin draft and open
   **My Own Model → Model on My Computer**. Select **Get pairing code**.
4. Paste the code in the Connector, select a model and click **Connect**.
   Keep the app open while ENTTY checks the model. When ENTTY shows that the
   model is ready, select **Bring My Twin to Life**.
5. To stop work, select **Disconnect** or close the app. In your Twin's
   ENTTY settings you can revoke the computer's access. To switch models,
   select another model in the Connector, click **Connect**, then check the
   new model in ENTTY's Twin settings.

This is an unsigned 64-bit Windows test build. Pairing needs ENTTY's matching
backend and website release. The release remains local. Use the tested build
from this project and leave Windows security settings enabled.

The first Windows build detects Ollama and current LM Studio servers at their
default loopback addresses. Ollama cloud entries and LM Studio embedding or
decision models are excluded. An LM Studio server that requires a local API
token is outside this release.

For a Sentient created through **Bring Your Model**, open **ENTTY Connector
for Sentients** from the Start menu. Both shortcuts use the same Connector
app and protocol. Each keeps its own pairing, so an existing Twin keeps its
connection. The apps take turns when they need to run a model.

### Build and test

Install PyInstaller 6.22.3 in a build directory and use the portable NSIS 3.12
compiler. From this folder, run the following with those two locations.

```powershell
./build-windows.ps1 -MakeNsis <path-to-makensis.exe> -PythonBuildTools <python-build-directory>
python -m unittest discover -s . -p "test_*.py"
```

The app bundle is produced under `.test-tools/connector-release/app`. The
installer is written to `public/downloads/entty-connector-setup.exe`. The
Connector uses the version 2 API in [the protocol guide](../TWIN-CONNECTOR-PROTOCOL.md).

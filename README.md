# fetchxmac

Standalone macOS project for reading your X home feed in the terminal and optionally posting from the same session.

## Requirements

- macOS
- Python 3.11+
- Google Chrome installed at `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`
- an X account you can log into in a normal browser session

If Chrome is installed elsewhere, set `FETCHXMAC_CHROME_BIN`.

## Install

Run this from inside the `fetchxmac` folder:

```bash
python -m pip install -e .
```

## Usage

```bash
fetchxmac
fetchxmac --posts 30
fetchxmac --show-browser
fetchxmac --relogin
fetchxmac --delay-ms 1500 --timeout-ms 20000
fetchxmac-kill
```

## Session Storage

```text
~/Library/Application Support/fetchxmac/uc_profile
```

## Tests

```bash
python -m unittest discover -s tests -v
```

# SHANI_PDF_EDITOR

A web tool for deterministic, command-based PDF text replacement. It finds exact matches, asks the user to select occurrences when there are several, and changes only selected text regions. Image and vector-graphic redaction is disabled.

## Supported command

```text
replace "exact old text" with "new text"
```

Single quotes and unquoted text also work. For safety, this is a deterministic command parser—not a generative AI call.

## Run locally

### Docker (recommended)
```bash
docker build -t exactpdf .
docker run --rm -p 8000:8000 exactpdf
```
Open http://localhost:8000.

### Python
```bash
python -m venv .venv
. .venv/bin/activate             # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Put it online with a URL

### Render
1. Create a GitHub repository and push this folder:
   ```bash
   git init && git add . && git commit -m "Deploy SHANI_PDF_EDITOR"
   git branch -M main
   git remote add origin https://github.com/YOUR_NAME/exactpdf.git
   git push -u origin main
   ```
2. Go to https://dashboard.render.com, choose **New > Blueprint**, connect the repository, and approve `render.yaml`.
3. Render builds the Dockerfile and gives you a public URL such as `https://shani-pdf-editor.onrender.com`.

### Railway
1. Push to GitHub as above.
2. Go to https://railway.app, choose **New Project > Deploy from GitHub repo**, and select the repository.
3. In **Settings > Networking**, click **Generate Domain**. Railway uses `railway.json` and the Dockerfile automatically.

### Any Docker host
Build the Dockerfile and route HTTPS traffic to container port 8000. Set `PORT` if the provider requires a different port.

## Data and safety notes

- Uploaded files are stored in an ephemeral server session and removed opportunistically after 6 hours (`SESSION_HOURS`). Download edits promptly.
- For production, add authentication, malware scanning, rate limiting, encrypted object storage, and a scheduled deletion worker.
- Run one application replica with local session storage. For horizontal scaling, replace `DATA_DIR` storage with shared encrypted storage.
- Text is replaced by tightly scoped PDF redaction; PyMuPDF is explicitly told not to redact overlapping images or line art.
- PDF text editing is not word processing. If replacement text cannot fit—even after reducing to 4 pt—the operation is rejected. Fonts may be substituted with Helvetica. Scanned/image-only PDFs need OCR and are not supported because OCR could violate the “change nothing else” guarantee.
- Signed PDFs will lose signature validity after any edit, as expected.

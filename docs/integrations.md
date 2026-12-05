# Web search, document reading and dictation

Oustal's chat can use three optional services. None is needed: Oustal stays a single light container, and each
service is your choice. You run each one in its own container, then attach it in **Settings → Assistant**
(administrator): switch it on, give its address, press **Test**, then **Save**. A service that is switched off shows
nowhere in the chat.

| Service | What it adds | Without it |
|---|---|---|
| [SearXNG](https://docs.searxng.org/) | **Web search** in the chat: the "+" menu offers Off / Auto / Always, answers cite numbered sources | No web search |
| [docling-serve](https://github.com/docling-project/docling-serve) | Reads attached **Word, PowerPoint, Excel, HTML, PDF**… (layout, tables, OCR) | Oustal reads PDF and plain text files itself; other documents are refused |
| A **Whisper** server with the OpenAI API, e.g. [speaches](https://speaches.ai/) | **Dictation**: a microphone in the chat and in "Ask AI"; the text lands in the message box, to read before sending | No microphone |

The addresses are trusted settings: they can be machines of your local network (`http://searxng:8080` on the same
Docker network, or `http://192.0.2.10:8888`). Keep these services on your network, not on the internet.

The snippets below are minimal: add them to the `compose.yaml` that runs Oustal (same network, so Oustal reaches them
by their service name), or run them anywhere Oustal can reach.

## Web search: SearXNG

```yaml
services:
  searxng:
    image: docker.io/searxng/searxng:latest
    restart: unless-stopped
    volumes:
      - ./searxng:/etc/searxng          # settings.yml below
```

`./searxng/settings.yml`:

```yaml
use_default_settings: true
server:
  secret_key: change-me-to-a-long-random-string
  limiter: false          # a private instance: Oustal is its only client
search:
  formats: [html, json]   # Oustal reads the JSON format: without "json", SearXNG answers 403
```

- **JSON must be enabled** (`search.formats`), or the Test in Settings says so.
- The **limiter** protects public instances from bots and can block Oustal's requests. For an instance only Oustal
  uses, turn it off; if you keep it on, let Oustal's address through (`botdetection` pass lists in `limiter.toml`).
- In Oustal: Settings → Assistant → Web search → address `http://searxng:8080`.

In the chat, the "+" menu → **Web search** sets it per conversation: **Auto** (the default: the model searches when it
helps, and may read a result page), **Always** (one search with your message before each answer) or **Off**. Page
reading never reaches an address of your local network.

## Document reading: docling-serve

```yaml
services:
  docling:
    image: quay.io/docling-project/docling-serve:latest      # CPU; -cu126 / -cu128 images for an NVIDIA GPU
    restart: unless-stopped
    environment:
      DOCLING_SERVE_API_KEY: optional-key                   # then give the same key in Settings
```

In Oustal: Settings → Assistant → Document reading → address `http://docling:5001` (and the key, if you set one).
Converting a long PDF on a CPU takes a while: the file's chip shows a spinner until its text is read.

Oustal reads every PDF itself too (a light reader: text drawn by software, tables kept row by row; no OCR). When
docling-serve gives clearly less text than that reader (it can take a page's text for a picture) or fails, Oustal's
own reading is used, so that a document never reaches the model with most of its text missing. A scanned PDF has no
text of its own: only docling-serve (OCR) reads it.

Attached files: 5 per message, 20 MB each. Pictures (JPEG, PNG) go to the model when it reads pictures (Settings →
Models → Choose models → **Images**); a document's text is added to the question with its name, cut after 30,000
characters with a note.

## Dictation: a Whisper server (speaches)

Any server with the OpenAI transcription API (`POST /v1/audio/transcriptions`) works. With speaches:

```yaml
services:
  whisper:
    image: ghcr.io/speaches-ai/speaches:latest-cpu          # or latest-cuda-12.6.3 for an NVIDIA GPU
    restart: unless-stopped
    volumes:
      - whisper-models:/home/ubuntu/.cache/huggingface/hub
    # environment:
    #   API_KEY: optional-key                               # then give the same key in Settings

volumes:
  whisper-models:
```

Download a model once (it is kept in the volume), for example the fast multilingual large-v3 turbo:

```sh
docker compose exec whisper curl -X POST http://localhost:8000/v1/models/deepdml/faster-whisper-large-v3-turbo-ct2
```

On a small CPU, a smaller model (`Systran/faster-whisper-small`) answers faster.

In Oustal: Settings → Assistant → Dictation → address `http://whisper:8000`, then pick the model in the list the
server gives (`GET /v1/models`, read as soon as the address is typed): with speaches, only its speech recognition
models are listed. Behind a proxy such as [llama-swap](https://github.com/mostlygeek/llama-swap), which lists its
language models too, every model is listed and the one whose name says "whisper" is chosen. **Other** lets you type a
name; when the list cannot be read, the field is a free text box. The Test checks that the server lists that model.

A speech server unloads its model when idle, so the first dictation after a while waits for it to load. Pressing the
microphone sends the server a short silent recording at once (at most once a minute), so that the model loads while
you speak.

**whisper.cpp instead of speaches** (an AMD or Intel GPU through Vulkan, or Apple silicon): build `whisper-server`
(`cmake -B build -DGGML_VULKAN=ON && cmake --build build --target whisper-server`), download
`ggml-large-v3-turbo.bin`, and serve it with the OpenAI path, behind llama-swap or alone:

```yaml
# llama-swap config.yaml
models:
  "whisper-large-v3-turbo":
    cmd: /opt/whisper/whisper-server --host 127.0.0.1 --port ${PORT} -m /models/ggml-large-v3-turbo.bin -l auto --request-path /v1/audio --inference-path /transcriptions
    checkEndpoint: /v1/audio/health
    ttl: 0
```

The browser records at most two minutes and turns the recording into 16 kHz mono WAV before sending it (any
server reads it, whisper.cpp without ffmpeg included; a recording the browser cannot decode is sent as it is). Oustal
sends it to the server with the person's interface
language. Browsers only give the microphone to a page served over **HTTPS** (or `localhost`): put Oustal behind your
reverse proxy with a certificate to dictate from another device.

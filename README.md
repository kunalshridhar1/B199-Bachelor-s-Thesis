# LectureLoop

A local-first web application that turns lecture transcripts or recordings into instructor-reviewed practice quizzes.

## Overview

LectureLoop helps instructors prepare summaries and question banks from existing lecture material. Instructors review and edit drafts before publishing. Students receive randomized quiz versions, submit an attempt, and see their score. Instructors can review results and export them as CSV.

The default workflow runs locally without a hosted AI API key. Optional hosted language-model and speech-recognition services can be configured when needed.

## Features

- **Lecture processing:** Accepts pasted transcripts, notes, and MP4 recordings in English or German.
- **Instructor review:** Edit summaries, questions, answer keys, explanations, topics, difficulty labels, and quiz length before publication.
- **Question formats:** Supports multiple-choice and true/false questions. The default local drafting method creates recall-oriented multiple-choice items.
- **Practice quizzes:** Assigns each demo student a stable, randomized booklet and scores one submitted attempt.
- **Instructor tools:** Review scores, download CSV results, and delete unpublished drafts.
- **Canvas launch:** Includes an LTI 1.3 login and launch flow with course and role scoping. A live Canvas installation still requires administrator registration and deployment.

## Technology stack

- Python 3.11+
- Flask
- SQLite
- HTML, CSS, and JavaScript
- FFmpeg for MP4 processing
- Optional local Whisper speech recognition
- Optional hosted OpenAI language-model and transcription services

## Quick start

### Requirements

Install Python 3.11 or later. FFmpeg is only required for video workflows; pasted transcripts work without it.
The commands below use Python 3.11; if you use another supported version, substitute its executable name.

### Create an environment and install dependencies

On macOS or Linux:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
```

Then, from the project folder, install the dependencies and start LectureLoop:

```sh
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:3000](http://127.0.0.1:3000). If the port is already in use, stop the other LectureLoop server before starting another one.

## Try the demo

Open **Solar energy and Earth’s radiation balance** to see the sample question bank and quiz. Use **Demo role** to switch among Alex, Sam, and Robin, submit attempts, and view results. Switch back to Instructor to open the results page and download a CSV file. Demo data is stored locally and remains available when the app restarts.

### Try the video workflow

Install FFmpeg and confirm that `ffmpeg -version` works in the terminal. Then:

1. From the instructor dashboard, select **New lecture**.
2. Upload `examples/LectureLoop-DE-Photovoltaik.mp4` and select German.
3. Generate the draft, review and edit the material, then publish the quiz.
4. Switch among the demo students, submit attempts, and review the results as Instructor.

## Lecture processing and drafting

LectureLoop accepts transcripts or notes between 40 and 120,000 characters, or MP4 videos up to 250 MB and two hours long. Video processing uses FFmpeg to extract embedded captions. If usable captions are unavailable, speech recognition must be configured.

The default local drafting method selects source sentences for summaries and creates fill-in-the-blank multiple-choice questions. It does not require an external language model or API key. Video summaries can include approximate source timestamps; pasted transcripts produce untimed sections.

### Optional hosted model services

To enable hosted drafting, copy `.env.example` to `.env`, set `OPENAI_API_KEY`, and restart the app. The hosted model can generate summaries and multiple-choice or true/false questions. When hosted transcription is used for an MP4 without usable captions, audio segments are sent to the configured transcription service. The draft records its source and drafting method.

### Optional local speech recognition

Install the [open-source Whisper CLI](https://github.com/openai/whisper#setup), then set these values in `.env`:

```dotenv
WHISPER_CLI=whisper
WHISPER_MODEL=small
```

Use a multilingual model for German. If Whisper is installed as a Python package but its command is not on `PATH`, set `WHISPER_PYTHON` to the Python executable that has Whisper installed. Whisper may download model weights the first time it runs. With local transcription and the default local drafting method, media processing stays on the host.

## Project structure

| Path | Purpose |
| --- | --- |
| `app.py` | Flask application entry point |
| `backend/application.py` | Routes, sessions, and application setup |
| `backend/assessment.py` | Question validation, allocation, and quiz booklets |
| `backend/canvas.py` | LTI 1.3 configuration, login, and launch |
| `backend/media.py` | Transcript, caption, speech, and draft processing |
| `backend/storage.py` | SQLite storage and session helpers |
| `backend/demo_data.json` | Sample course and quiz data |
| `frontend/` | HTML, CSS, and JavaScript interface |
| `tests/` | Workflow and Canvas verification |
| `examples/` | German captioned sample video |

The app uses the existing `data/lectureloop.sqlite` database format. Stop the previous server before using the same database with this version. When moving the database, keep its associated SQLite WAL files or create a SQLite backup.

## Canvas integration (LTI 1.3)

LectureLoop contains an LTI 1.3 launch implementation, but it is not registered with a university Canvas instance by default. A real connection requires a publicly reachable HTTPS deployment and a Canvas administrator to register and enable the tool.

1. Deploy LectureLoop behind an HTTPS reverse proxy with a persistent `DATA_DIR`. Set `PUBLIC_URL` to the public HTTPS origin, such as `https://lectures.example.edu`.
2. Run one application process with a production WSGI server. For example, install Waitress and run:

   ```sh
   python -m pip install waitress
   waitress-serve --listen=127.0.0.1:3000 --threads=8 app:app
   ```

   Configure the proxy upload limit and timeout for lecture recordings. A single process is required for the current background processing and startup-recovery design.
3. Ask a Canvas account administrator to create and enable an LTI Developer Key using `https://lectures.example.edu/lti/config.json` as the configuration URL. The configured redirect URI is `https://lectures.example.edu/lti/launch`.
4. Install the tool in a test course with the Developer Key's Client ID. Obtain the installation's Deployment ID from the course's external app settings.
5. Set `CANVAS_CLIENT_ID` and `CANVAS_DEPLOYMENT_ID` in `.env`, then restart LectureLoop. For Canvas Beta or Test, configure the matching issuer, authorization endpoint, and signing-key URL. Self-hosted Canvas may require a custom platform configuration.
6. Test a launch as both an instructor and an enrolled student. Confirm that instructors can publish and review results and students can take quizzes and view their own scores.

The current integration supports one configured deployment and course-navigation access. Quiz results remain in LectureLoop; Canvas Gradebook synchronization and full course-roster import are not implemented.

## Data, privacy, and limitations

Canvas launches provide the course and user identity. LectureLoop stores a hashed user identifier, a display name when available, published learning material, quiz attempts, and scores in SQLite. Temporary video and audio files are deleted after processing; database records and backups require separate retention and deletion procedures.

When hosted services are enabled, lecture text may be sent to the configured language-model service, and audio segments may be sent to the configured transcription service. Lectures and transcripts can contain personal information. Before using real course material or student accounts, obtain the university's approval for hosting and any external processing, and establish retention and deletion procedures. [European Commission GDPR principles](https://commission.europa.eu/law/law-topic/data-protection/information-business-and-organisations/principles-gdpr_en).

LectureLoop is a prototype. It does not provide institutional account registration, Gradebook synchronization, a full roster, automated data-retention controls, or a formal accessibility or security certification.

## Verification

Run the Python verification suite with:

```sh
python -m unittest discover -s tests -v
```

The tests cover workflow behavior, question allocation, SQLite migration, grading, and Canvas launch checks. Canvas tests use generated test credentials and simulated platform signing keys; they do not verify a live university Canvas installation. FFmpeg-dependent video checks require FFmpeg to be installed.

## License

This project is licensed under the [MIT License](LICENSE).

## Author

👨‍💻 **Kunal Shridhar**  
📧 [shridharkunal2005@gmail.com](mailto:shridharkunal2005@gmail.com)  
🔗 [GitHub](https://github.com/kunalshridhar1)

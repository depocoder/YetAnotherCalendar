# 🗓️ YetAnotherCalendar

[![Python](https://img.shields.io/badge/python-3.13.7+-blue.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Linting: Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/charliermarsh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)


[![Redis](https://img.shields.io/badge/redis-%23DD0031.svg?style=for-the-badge&logo=redis&logoColor=white&style=flat)](https://redis.io/)
[![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white&style=flat)](https://www.docker.com/)
[![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=for-the-badge&logo=fastapi&style=flat)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/pydantic/pydantic/main/docs/badge/v2.json)](https://docs.pydantic.dev/latest/contributing/#badges)

## 📝 Overview

YetAnotherCalendar was created to provide a superior alternative to Modeus/Netology calendars with enhanced features and
better user experience. It combines multiple educational platforms into a single, convenient calendar interface.

## ✨ Features

* 📱 **Responsive Interface** - Works seamlessly on all devices
* 🔄 **Export to ICS** - Sync with Google Calendar, Apple Calendar, and more
* 🌍 **Timezone Support** - Automatic timezone handling (default Moscow)
* 🔌 **Multi-Platform Integration** - Modeus + Netology + LMS unified
* 📦 **Redis Caching** - Lightning-fast performance with smart caching (14-day retention)
* 🏷️ **Event Management** - Custom tagging and categorization with source attribution
* 🔍 **Advanced Search** - Powerful filtering and search capabilities
* 🔒 **Enterprise Security** - Rate limiting, JWT tokens, and brute force protection
* 👨‍🏫 **Admin Panel** - Secure tutor authentication with donor account system
* 🚀 **High Performance** - Async Python with optimized database queries
* 📊 **Production Monitoring** - Rollbar error tracking with sensitive data scrubbing
* 🔗 **MTS Link Management** - Custom webinar redirect system with Redis storage
* 🛡️ **Security Hardening** - Comprehensive field scrubbing for all authentication tokens

## Netology webinar subtitles

The Netology and bulk calendar responses include `subtitles_url` next to `video_url`.
It is a relative, signed GET path for a Kinescope recording, or `null` for unsupported or
missing recordings. A separate video in the schedule is eligible only with an explicit
one-to-one webinar reference in the same lesson and no conflicting times. A shared
lesson ID, title or date alone is insufficient.

Opening the week makes no requests to Kinescope. On demand the API reads the public player
configuration, prefers a manual Russian track, and downloads the validated WebVTT file
without sending user credentials. A missing Russian track returns 404. An invalid signature
returns 403. Unavailable or ambiguous upstream data returns 502. A successful response is
an attachment with a private 15-minute browser cache. The reader and both downloads reuse
the same file while the event card stays open.

Treat the URL as a bearer link. Anyone with the URL can use it while the signing key and
the recording remain available. Exclude these paths from proxy logs as shown in
`deploy/nginx-mask-subscription-secrets.conf`. Do not commit real recording links or transcripts.

## Yandex Calendar webinar sync

Open `/admin/calendar-links` as a tutor and expand **Яндекс Календарь по потокам**.
Paste the public Yandex widget URL for each admission year, then choose **Сохранить календари**.
Use one distinct `layer_ids` value per year. Clear a field and save to stop importing that cohort.
No calendars are included in the repository. Before the first save, optional defaults can be
supplied in the server's private `backend/.env` via `YET_ANOTHER_CALENDAR_YANDEX_LAYERS`,
a JSON object mapping admission years to numeric layer IDs. Keep real IDs and links out of Git.
The API discards account identifiers and other extraneous parameters from pasted URLs.
The tutor-only `GET` and `PUT /api/mts/yandex-calendars` endpoints read and replace the whole
`calendars` map in Redis without expiration. Saving an empty map disables all imports.

The API starts the task at startup. A shared Redis key allows one worker to run every 15 minutes.
Each run checks today and the next six days in Moscow for the default Modeus IT profile (09.03.02).
The worker reads public widget data without a Yandex account and uses the existing Modeus donor account.
It accepts a single MTS Link join URL from an event description. It checks the time, course
and all Modeus attendees with the teacher role, regardless of their order. A bare Java backend
title without a teacher requires an exact subject, compatible group, exact start and end times,
a unique webinar URL and a unique external ID equal to the lesson UUID.
English matches check full teacher names, levels and class numbers. When several teachers
are assigned, a single unambiguous full name can confirm an otherwise verified lesson.
Consecutive English and Java lessons also need the same course, team, cycle and named teacher,
and must span the meeting. A conflicting event can block the import even without a link.
The matcher recognizes abbreviated English classes, workshop titles and omitted semester numbers
for specific courses. Assessments without a course record require the entire assessment title
and teacher surname. Cancellations are excluded.
Consecutive lessons can share a meeting. Parallel lessons can share one only when the widget
explicitly lists all groups and their full codes exactly match the Modeus lessons, one per group.
The course, teacher and both time boundaries must agree. When the actual lesson teams differ
from the cycle codes (as in philosophy assessments), the entire list must match those teams.
This also requires a common teacher by full name and person ID, a unique external ID for one
of the lessons, a unique link and no conflicting group in the lesson title. Codes from
different numbering systems cannot be mixed to complete a list.
If the widget names a practice and a consultation separately, the lessons must follow the listed
order without overlap and span the webinar. An incomplete list, a duplicate group, a competing
event or a missing link prevents the shared import. Manual links stay protected for each lesson.

Only automatic links can be refreshed by the worker. Existing links and tutor edits take precedence.
Deleting a webinar in the tutor panel suppresses reimport for the normal link lifetime (14 days by default).
Disabling a source or a failed fetch leaves existing links in place until their usual expiration.
The widget uses an internal Yandex endpoint. Check the API logs for cohort errors if the response format changes.

The public service monitor counts actual widget and event requests, including errors and
latency. It exposes sync times without calendar IDs, links or event details. Yandex can turn
the overall indicator red only after **more than 24 hours** of continuous failures across
all configured cohorts. A valid events list from any cohort, even an empty one, ends that
outage. A successful widget load alone does not. Partial failures only appear in the Yandex
row. Modeus or link storage errors do not count against Yandex. Disabling imports or a gap
of more than 35 minutes between runs resets the outage clock.

## 🚀 Getting Started

### Prerequisites

- Python 3.13.7 or later in the 3.13 series
- Docker and Docker Compose (optional)

### Installation

#### 1. Using uv (Recommended)

[uv](https://github.com/astral-sh/uv) is a fast Python package installer and resolver.

```bash
# On macOS and Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Clone the repository
git clone https://github.com/depocoder/YetAnotherCalendar.git
cd YetAnotherCalendar/backend

# Install dependencies
uv sync --locked

# Create environment file
cp .env.dist .env
# Edit .env with your configuration (see Environment Variables section below)

# install pre-commit hooks
uv run pre-commit install

# Run the application
uv run python -m yet_another_calendar
```

#### 2. Using Docker Compose

```bash
# Clone the repository
git clone https://github.com/depocoder/YetAnotherCalendar.git
cd YetAnotherCalendar

# Create environment file
cp .env.dist .env
# Edit .env with your configuration (see Environment Variables section below)

# Start the services
docker compose up --build -d
```

## 🔧 Environment Variables

Configure your application by setting these environment variables in your `.env` file:

### 🏗️ **Core Settings**
```bash
YET_ANOTHER_CALENDAR_WORKERS_COUNT=10          # 🔄 Number of uvicorn workers
YET_ANOTHER_CALENDAR_DEBUG=False               # 🐛 Enable debug mode
```

### 🔐 **Security & Authentication**
```bash
# Tutor Admin Panel Authentication
YET_ANOTHER_CALENDAR_TUTOR_PASSWORD_HASH=""            # 🔒 Hashed password for admin access
YET_ANOTHER_CALENDAR_TUTOR_SECRET_KEY=""               # 🔑 JWT secret key for tutor tokens

# Modeus Donor Account (for tutors to access student schedules)
YET_ANOTHER_CALENDAR_MODEUS_USERNAME=""                # 👤 Modeus donor account username
YET_ANOTHER_CALENDAR_MODEUS_PASSWORD=""                # 🔐 Modeus donor account password
```

### 🛡️ **Rate Limiting Protection**
```bash
YET_ANOTHER_CALENDAR_LOGIN_MAX_ATTEMPTS=5              # 🚫 Max failed login attempts
YET_ANOTHER_CALENDAR_LOGIN_LOCKOUT_TIME=900            # ⏱️ Lockout time in seconds (15 min)
```

### 🌐 **External Services**
```bash
# Netology Integration
NETOLOGY_DEFAULT_COURSE_ID=45526                       # 📚 Default course ID
NETOLOGY_COURSE_NAME="Разработка IT-продуктов"         # 📖 Course name
NETOLOGY_URL="https://netology.ru"                     # 🔗 Netology base URL

# Application Domain
YET_ANOTHER_CALENDAR_APP_DOMAIN="https://yetanothercalendar.ru"  # 🌍 Your domain
```

### 🛡️ **Error Monitoring & Logging**
```bash
# Rollbar Integration (Production Error Tracking)
YET_ANOTHER_CALENDAR_ROLLBAR_TOKEN=""                  # 🔍 Rollbar access token  
YET_ANOTHER_CALENDAR_ROLLBAR_ENVIRONMENT="production"   # 🏷️ Environment (dev/staging/production)
```

### ⚙️ **Generate Password Hash**
To set up admin access, run this script to generate a secure password hash:

```bash
cd backend
python generate_password_hash.py
```

Copy the generated hash to your `.env` file as `YET_ANOTHER_CALENDAR_TUTOR_PASSWORD_HASH`.

## 🐛 Debugging

### Python Debug with VS Code

The application includes debugpy integration for remote debugging during development.

#### Setup & Usage

1. **Start the application in debug mode**:
   ```bash
   # Set debug mode in .env
   YET_ANOTHER_CALENDAR_DEBUG=True
   
   # Using Docker Compose (recommended)
   docker compose up --build
   
2. **In VS Code**:
   - Open the project folder containing `.vscode/launch.json`
   - Go to Run and Debug (Ctrl+Shift+D)
   - Select "Python debug backend" configuration
   - Click "Start Debugging" (F5)

#### Configuration Details

- **Debug Port**: 5678 (automatically exposed in Docker)
- **Path Mapping**: 
  - Local: `${workspaceFolder}/backend` 
  - Remote: `/app/src` (inside Docker container)
- **Connection**: Attaches to running application (not launch mode)

#### When Debug Mode is Active

- Debugpy listens on `0.0.0.0:5678` inside the container
- Port 5678 is exposed via Docker Compose
- VS Code can attach and set breakpoints in your backend code
- `justMyCode: true` - only debug your application code (not libraries)

#### Troubleshooting

- Ensure `YET_ANOTHER_CALENDAR_DEBUG=True` in your `.env` file
- Check that port 5678 is not used by another process
- Restart the Docker container after changing debug settings
- Verify VS Code is using the correct launch configuration

## 📖 Documentation

### 📊 **API Documentation**

Once the application is running, you can access the interactive API documentation:

- 🎯 **Swagger UI**: [http://localhost:8000/api/docs](http://localhost:8000/api/docs)
- 📚 **ReDoc**: [http://localhost:8000/api/redoc](http://localhost:8000/api/redoc)

![Swagger](https://github.com/user-attachments/assets/bca25df5-fd1a-4942-adb8-72f3f18ab178)

### 👨‍🏫 **Admin Panel Access**

After setting up your tutor password, access the admin panel at:
- 🔐 **Admin Login**: [http://localhost:3000/admin/login](http://localhost:3000/admin/login)
- 📅 **Calendar Links**: [http://localhost:3000/admin/calendar-links](http://localhost:3000/admin/calendar-links)

## 🙏 Acknowledgements

- [FastAPI](https://fastapi.tiangolo.com/)
- [Pydantic](https://pydantic-docs.helpmanual.io/)
- [React](https://reactjs.org/)
- [Redis](https://redis.io/)


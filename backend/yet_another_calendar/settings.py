import enum
from pathlib import Path
from tempfile import gettempdir

from environs import Env
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, field_validator
from yarl import URL

TEMP_DIR = Path(gettempdir())
env = Env()
env.read_env()


class LogLevel(enum.StrEnum):
    """Possible log levels."""

    NOTSET = "NOTSET"
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    FATAL = "FATAL"


class Settings(BaseSettings):
    """
    Application settings.

    These parameters can be configured
    with environment variables.
    """

    host: str = "127.0.0.1"
    port: int = 8000
    # quantity of workers for uvicorn
    workers_count: int = 1
    # Enable uvicorn reloading, debug and docs
    debug: bool = env.bool("YET_ANOTHER_CALENDAR_DEBUG", False)

    log_level: LogLevel = LogLevel.INFO

    # Variables for Redis
    redis_host: str = "yet_another_calendar-redis"
    redis_port: int = 6379
    redis_user: str | None = None
    redis_pass: str | None = None
    redis_base: int | None = None
    redis_cookie_key: str = "MODEUS_JWT"
    redis_jwt_time_live: int = 60 * 60 * 12  # 12 hours
    redis_events_time_live: int = 60 * 60 * 24 * 14  # 2 weeks
    redis_week_live: int = 60 * 60 * 24 * 7  # 1 weeks
    redis_utmn_teachers_time_live: int = 60 * 60 * 24 * 30  # 30 days
    redis_modeus_profiles_time_live: int = 60 * 60 * 24  # 1 day
    redis_prefix: str = 'FastAPI-redis'
    redis_lesson_prefix: str = "calendar"
    redis_week_metrix_prefix: str = "metrix"
    # Anonymous counter of follow-throughs of the links tutors leave on the
    # lessons: one number per UTC day, nothing about who followed them.
    redis_redirect_metrix_prefix: str = "redirect_metrix"
    redis_redirect_metrix_live: int = 60 * 60 * 24 * 31  # 31 days: the reported month plus the current day
    # A calendar built while an upstream was down is retried this often:
    # the cached copy keeps serving the parts that are still down.
    redis_degraded_retry_time: int = 60 * 5  # 5 minutes
    # Anonymous upstream health counters (5-minute buckets) and how long
    # the aggregated summary served to every open calendar is cached.
    health_bucket_time_live: int = 60 * 60 * 25  # 25 hours: a full day window plus the current bucket
    health_summary_time_live: int = 30

    retry_tries: int = 5
    retry_delay: int = 3

    netology_default_course_id: int = env.int("NETOLOGY_DEFAULT_COURSE_ID", 45526)
    netology_course_name: str = env.str(
        "NETOLOGY_COURSE_NAME", "Разработка ИТ-продуктов и информационных систем",
    )
    # ICS subscription by URL: credentials are stored encrypted, the key is
    # derived from the URL secret + this server-side pepper. Feature is
    # disabled until the pepper is configured.
    ics_pepper: str = env.str("YET_ANOTHER_CALENDAR_ICS_PEPPER", "")
    # 1 hour: webinar links appear in Netology shortly before the event,
    # a longer cache made subscribed calendars miss them.
    ics_cache_time_live: int = env.int("YET_ANOTHER_CALENDAR_ICS_CACHE_TTL", 60 * 60)
    ics_tokens_time_live: int = env.int("YET_ANOTHER_CALENDAR_ICS_TOKENS_TTL", 60 * 60 * 20)
    ics_weeks_past: int = env.int("YET_ANOTHER_CALENDAR_ICS_WEEKS_PAST", 1)
    ics_weeks_future: int = env.int("YET_ANOTHER_CALENDAR_ICS_WEEKS_FUTURE", 3)
    # Sliding lifetime of a credentials vault (remember me / subscriptions):
    # the countdown restarts on every use.
    vault_time_live: int = env.int("YET_ANOTHER_CALENDAR_VAULT_TTL", 60 * 60 * 24 * 90)

    netology_location_name: str = "Нетология"
    netology_url: str = env.str("NETOLOGY_URL", "https://netology.ru")

    test_parent_path: Path = Path(__file__).parent / "tests"

    netology_base_url: str = "https://netology.ru"
    netology_get_programs_part: str = '/backend/api/user/professions/{calendar_id}/schedule'
    netology_get_events_part: str = '/backend/api/user/programs/{program_id}/schedule'
    netology_sign_in_part: str = '/backend/api/user/sign_in'
    # Keep login below the reverse proxy timeout.  The integration retries
    # transient failures, but users must still receive our structured error
    # instead of an nginx 504 page when Netology itself hangs.
    netology_auth_deadline: float = 20.0
    netology_get_course_part: str = '/backend/api/user/programs/calendar/filters'
    # Every program of the student at once, homework statuses included; slow (~4 s).
    netology_student_calendar_part: str = '/backend/api/user/student_learning/calendar'
    netology_student_actual_part: str = '/backend/api/user/student_learning/actual'
    # The program's "all homework" page: every homework and test with its status and link.
    netology_program_homework_part: str = '/backend/api/user/programs/{program_id}/lesson_items'
    netology_homework_resource_types: tuple[str, ...] = (
        "LMS::LessonResources::Test", "LMS::LessonResources::Task", "LMS::LessonResources::Simulator",
    )

    modeus_base_url: str = "https://utmn.modeus.org/"
    modeus_login_part: str = "/schedule-calendar/assets/app.config.json"
    modeus_continue_auth_url: str = "https://auth.modeus.org/commonauth"
    modeus_search_events_part: str = "/schedule-calendar-v2/api/calendar/events/search"
    modeus_search_people_part: str = "/schedule-calendar-v2/api/people/persons/search"
    modeus_search_profiles_part: str = "/schedule-calendar-v2/api/curriculum/profiles/search"
    # Modeus pages search results, 10 per page unless asked otherwise: a day
    # of several cohorts has more events than that, so ask for one big page.
    modeus_search_page_size: int = 500
    # Student card of the Modeus "Мои результаты" page: grades need the
    # student's own token, so they are served to remembered users only.
    modeus_student_card_part: str = "/students-app/api/pages/student-card/my/primary"
    modeus_attendance_rates_part: str = "/students-app/api/pages/student-card/my/attendance-rates"
    modeus_ratings_part: str = "/students-app/api/pages/student-card/my/ratings"
    modeus_results_primary_part: str = "/students-app/api/pages/student-card/my/academic-period-results-table/primary"
    modeus_results_secondary_part: str = (
        "/students-app/api/pages/student-card/my/academic-period-results-table/secondary"
    )
    # Where a subject and the grades page live in Modeus itself (links from "Мои оценки").
    modeus_course_catalog_url: str = "https://utmn.modeus.org/courses/catalog/{course_unit_id}"
    modeus_my_results_url: str = "https://utmn.modeus.org/students-app/my-results"
    # Upper bound only: the token is dropped earlier when its own expiry is sooner.
    modeus_student_token_time_live: int = 60 * 60 * 12  # 12 hours

    # Donor account for tutors (no personal Modeus accounts needed)
    modeus_username: str = env.str("YET_ANOTHER_CALENDAR_MODEUS_USERNAME", "")
    modeus_password: str = env.str("YET_ANOTHER_CALENDAR_MODEUS_PASSWORD", "")

    # Optional private defaults, used only until a tutor saves the calendar settings.
    yandex_layers: dict[int, int] = Field(default_factory=dict, repr=False)

    utmn_base_url: str = "https://www.utmn.ru"
    utmn_get_teachers_part: str = "/o-tyumgu/sotrudniki/?PAGEN_1={page}"

    # Tutor authentication (password in hashed format)
    tutor_password_hash: str = env.str("YET_ANOTHER_CALENDAR_TUTOR_PASSWORD_HASH", "")
    tutor_secret_key: str = env.str("YET_ANOTHER_CALENDAR_TUTOR_SECRET_KEY")
    tutor_jwt_time_live: int = 60 * 60 * 24 * 30  # 1 month

    # Rate limiting settings (applies to all login endpoints)
    login_max_attempts: int = env.int("YET_ANOTHER_CALENDAR_LOGIN_MAX_ATTEMPTS", 5)
    login_lockout_time: int = env.int("YET_ANOTHER_CALENDAR_LOGIN_LOCKOUT_TIME", 900)  # 15 minutes

    lms_base_url: str = "https://lms.utmn.ru"
    lms_get_user_part: str = "/webservice/rest/server.php"
    lms_get_course_part: str = '/webservice/rest/server.php'
    lms_get_extended_course_part: str = '/webservice/rest/server.php'
    lms_login_part: str = '/login/token.php'

    # Application domain for generating full URLs
    app_domain: str = env.str("YET_ANOTHER_CALENDAR_APP_DOMAIN", "https://yetanothercalendar.ru")

    rollbar_token: str = ""
    rollbar_environment: str = "dev"

    @property
    def redis_url(self) -> URL:
        """
        Assemble REDIS URL from settings.

        :return: redis URL.
        """
        path = ""
        if self.redis_base is not None:
            path = f"/{self.redis_base}"
        return URL.build(
            scheme="redis",
            host=self.redis_host,
            port=self.redis_port,
            user=self.redis_user,
            password=self.redis_pass,
            path=path,
        )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="YET_ANOTHER_CALENDAR_",
        env_file_encoding="utf-8",
    )

    @field_validator("modeus_username", mode="after")
    @classmethod
    def validate_modeus_username(cls, username: str) -> str:
        if not(username):
            raise ValueError("Modeus username should be set!")
        return username

    @field_validator("modeus_password", mode="after")
    @classmethod
    def validate_modeus_password(cls, password: str) -> str:
        if not(password):
            raise ValueError("Modeus password should be set!")
        return password

settings = Settings()

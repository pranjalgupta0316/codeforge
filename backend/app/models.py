"""Import every model module so SQLAlchemy metadata (and Alembic) sees all tables."""

from app.authentication import models as authentication_models  # noqa: F401
from app.code_review import models as code_review_models  # noqa: F401
from app.common.db import Base  # noqa: F401
from app.debugging import models as debugging_models  # noqa: F401
from app.repositories import models as repository_models  # noqa: F401
from app.task_management import models as task_models  # noqa: F401
from app.testing_engine import models as testing_models  # noqa: F401

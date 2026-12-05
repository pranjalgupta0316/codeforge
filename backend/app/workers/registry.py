"""Import job modules so their @register decorators populate the job registry."""

import app.code_review.service  # noqa: F401
import app.models  # noqa: F401
import app.repository_analysis.service  # noqa: F401
import app.testing_engine.service  # noqa: F401

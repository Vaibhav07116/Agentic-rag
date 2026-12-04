"""Test configuration.

The stub connectors are off in the application by default (see
`settings.use_mock_connectors`): their canned items are fabricated text, and a
live check showed the model citing them as if they were real evidence. The
graph tests, however, are about the full pipeline *including* the tool path, so
they enable the mocks here. One test flips them off again to prove the refusal
path.
"""

from app.core.config import settings

settings.use_mock_connectors = True

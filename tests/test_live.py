"""Calls to the real homologation services. Run with: pytest -m live"""

import pytest

from fiscal_mcp.core.registry import Environment, load_registry
from fiscal_mcp.services.status import service_status

pytestmark = pytest.mark.live


@pytest.mark.parametrize("service", sorted(s for s in load_registry().services if s != "LoginCms"))
def test_dummy(service):
    result = service_status(load_registry(), service, Environment.HOMOLOGATION)
    assert result["status"]

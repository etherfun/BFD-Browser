# SPDX-License-Identifier: AGPL-3.0-or-later
from .api_config import get_api_base_state


def api_settings(request):
    """Expose the effective API base and custom-override flags to templates."""
    return get_api_base_state(request)

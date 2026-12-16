# SPDX-License-Identifier: AGPL-3.0-or-later
"""Middleware for the per-browser API base cookie."""
from django.utils.cache import patch_vary_headers


class ApiBaseVaryMiddleware:
    """Make page-cache entries vary by cookie.

    The effective API base can be selected by a cookie. Adding ``Vary: Cookie``
    before ``UpdateCacheMiddleware`` stores the response keeps cached pages
    from being served for a different API base.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        patch_vary_headers(response, ('Cookie',))
        return response

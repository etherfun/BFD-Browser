# SPDX-License-Identifier: AGPL-3.0-or-later
from django.urls import path

from . import stats_api, views

urlpatterns = [
    path('', views.index, name='index'),
    path('api/getTotalStats', stats_api.get_total_stats, name='get_total_stats'),
    path('api/getDaysSavedFormatted', stats_api.get_days_saved_formatted, name='get_days_saved_formatted'),
    path('api/getTopUsers', stats_api.get_top_users, name='get_top_users'),
    path('api/getTopCategoryUsers', stats_api.get_top_category_users, name='get_top_category_users'),
    path('stats/api/total', stats_api.get_total_stats, name='stats_total'),
    path('stats/api/top-users', stats_api.get_top_users, name='stats_top_users'),
    path('stats/api/top-category-users', stats_api.get_top_category_users, name='stats_top_category_users'),
    path('stats/api/days-saved', stats_api.get_days_saved_formatted, name='stats_days_saved'),
    path('__bili_api__/<path:api_path>', views.bili_api_proxy, name='bili_api_proxy'),
    path('video/<str:videoid>/', views.video_detail, name='video'),
    path('settings/api/', views.api_settings, name='api_settings'),
    path('userid/<path:userid>/', views.userid_detail, name='userid'),
    path('username/<path:username>/', views.username_detail, name='username'),
    path('uuid/<path:uuid>/', views.uuid_detail, name='uuid'),
]

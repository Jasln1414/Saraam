"""
URL configuration for ecom project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import path, include
from django.conf.urls.static import static
from django.conf import settings
from django.views.generic import RedirectView
from cart_app import views
from django.conf.urls import handler404

urlpatterns = [
    path("dj_admin/", admin.site.urls),
    path("", include("accounts.urls")),
    path("", include("cart_app.urls")),
    path("admin/", include("admin_app.urls")),

    
    # The shop has its own login and sign-up pages
    path("accounts/login/", RedirectView.as_view(pattern_name="login")),
    path("accounts/signup/", RedirectView.as_view(pattern_name="register")),
    path("accounts/", include("allauth.urls")),
    


   
]  + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)


handler404 = "cart_app.views.custom_404"
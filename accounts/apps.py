import copy
import sys

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        if sys.version_info >= (3, 14):
            from django.template.context import BaseContext, Context

            def context_copy(self):
                duplicate = object.__new__(type(self))
                duplicate.__dict__ = self.__dict__.copy()
                duplicate.dicts = self.dicts[:]
                if hasattr(self, "render_context"):
                    duplicate.render_context = copy.copy(self.render_context)
                return duplicate

            def base_context_copy(self):
                duplicate = object.__new__(type(self))
                duplicate.__dict__ = self.__dict__.copy()
                duplicate.dicts = self.dicts[:]
                return duplicate

            Context.__copy__ = context_copy
            BaseContext.__copy__ = base_context_copy

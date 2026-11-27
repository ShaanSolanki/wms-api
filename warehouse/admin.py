from django.contrib import admin

from .models import Location, Movement, Pallet, Shuttle

admin.site.register([Location, Pallet, Movement, Shuttle])

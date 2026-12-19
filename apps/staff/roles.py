"""Who may do what in the staff panel.

- Owner: a superuser or a member of the "owner" group. Sees every barber, books for anyone.
- Barber: a user linked to an active barber profile. Sees and manages only their own visits.
"""

from apps.catalog.models import Barber

OWNER_GROUP = "owner"


def is_owner(user) -> bool:
    if not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or user.groups.filter(name=OWNER_GROUP).exists()


def own_barber(user) -> Barber | None:
    if not user.is_authenticated or not user.is_active:
        return None
    return Barber.objects.active().filter(user=user).first()


def visible_barbers(user) -> list[Barber]:
    if is_owner(user):
        return list(Barber.objects.active())
    barber = own_barber(user)
    return [barber] if barber else []


def can_use_panel(user) -> bool:
    return bool(visible_barbers(user)) or is_owner(user)


def needs_second_factor(user) -> bool:
    """Every account that can see client data: admin users and panel users."""
    return user.is_authenticated and (user.is_staff or user.is_superuser or can_use_panel(user))

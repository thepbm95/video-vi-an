"""Route modules. `install_routes` mounts them all under `/api`."""

from fastapi import FastAPI

from vian_studio.api.routes import (
    brand,
    claims,
    dish_labels,
    feedback,
    jobs,
    media,
    music,
    planning,
    restaurant,
    reviews,
    settings,
    sources,
    voices,
)

MODULES = (
    media,
    jobs,
    sources,
    planning,
    claims,
    reviews,
    brand,
    music,
    voices,
    settings,
    restaurant,
    feedback,
    dish_labels,
)


def install_routes(app: FastAPI) -> None:
    for module in MODULES:
        app.include_router(module.router, prefix="/api")

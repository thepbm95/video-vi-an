"""Route modules. `install_routes` mounts them all under `/api`."""

from fastapi import FastAPI

from vian_studio.api.routes import (
    brand,
    claims,
    coverage,
    dish_labels,
    feedback,
    flow,
    jobs,
    media,
    music,
    planning,
    restaurant,
    reviews,
    settings,
    sources,
    storyboard,
    suggestions_3d,
    timelines_edit,
    voices,
)

MODULES = (
    media,
    jobs,
    sources,
    planning,
    storyboard,
    coverage,
    flow,
    claims,
    timelines_edit,
    suggestions_3d,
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

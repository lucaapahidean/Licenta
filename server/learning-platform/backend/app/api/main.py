from fastapi import APIRouter

from app.api.routes import (
    assignments,
    courses,
    enrollments,
    evaluations,
    groups,
    login,
    notifications,
    review,
    submissions,
    users,
    utils,
    workspaces,
    moss,
)

api_router = APIRouter()
api_router.include_router(login.router)
api_router.include_router(users.router)
api_router.include_router(utils.router)
api_router.include_router(groups.router)
api_router.include_router(courses.router)
api_router.include_router(enrollments.router)
api_router.include_router(assignments.router)
api_router.include_router(workspaces.router)
api_router.include_router(submissions.router)
api_router.include_router(review.router)
api_router.include_router(evaluations.router)
api_router.include_router(notifications.router)
api_router.include_router(moss.router)

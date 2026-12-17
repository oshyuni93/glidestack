from fastapi import APIRouter
from app.api.v1.sources import router as sources_router
from app.api.v1.migration_plans import router as plans_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.targets import router as targets_router
from app.api.v1.cutover import router as cutover_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.users import router as users_router
from app.api.v1.scripts import router as scripts_router
from app.api.v1.agents import router as agents_router
from app.api.v1.adaptations import router as adaptations_router
from app.api.v1.image_migrations import router as image_migrations_router
from app.api.v1.mapping_profiles import router as mapping_profiles_router
from app.api.v1.protection_groups import router as protection_groups_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(sources_router)
api_v1_router.include_router(plans_router)
api_v1_router.include_router(jobs_router)
api_v1_router.include_router(targets_router)
api_v1_router.include_router(cutover_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(scripts_router)
api_v1_router.include_router(agents_router)
api_v1_router.include_router(adaptations_router)
api_v1_router.include_router(image_migrations_router)
api_v1_router.include_router(mapping_profiles_router)
api_v1_router.include_router(protection_groups_router)


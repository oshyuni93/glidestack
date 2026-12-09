import os
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.security import verify_staging_download_token

router = APIRouter(tags=["Staging Image Delivery (Harvester URL Import)"])


@router.api_route("/staging-images/{job_id}/{filename}", methods=["GET", "HEAD"])
def download_staging_qcow2(
    job_id: str,
    filename: str,
    token: str = Query(..., description="Short-lived HMAC-SHA256 signed download token"),
):
    """
    Closed-network Internal HTTP/HTTPS QCOW2 Delivery Endpoint (Detailed Design v1.1 Section 12.2 Option A).
    Harvester VirtualMachineImage (sourceType: download) pulls the verified QCOW2 directly from this URL.
    """
    # Strict path traversal guard
    if any(sep in job_id or sep in filename for sep in ("/", "\\", "..")):
        raise HTTPException(status_code=400, detail="Invalid staging artifact path")
    if not filename.endswith(".qcow2"):
        raise HTTPException(status_code=403, detail="Only verified .qcow2 artifacts may be served")
    if not verify_staging_download_token(job_id, filename, token):
        raise HTTPException(status_code=403, detail="Invalid or expired staging download token")

    full_path = os.path.abspath(os.path.join(settings.staging_storage_path, job_id, filename))
    staging_root = os.path.abspath(settings.staging_storage_path)
    if not full_path.startswith(staging_root + os.sep) or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Staged QCOW2 image not found")

    return FileResponse(
        path=full_path,
        media_type="application/octet-stream",
        filename=filename,
    )

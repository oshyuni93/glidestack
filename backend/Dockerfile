FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    qemu-utils \
    qemu-system-x86 \
    ovmf \
    openssh-client \
    curl \
    ca-certificates \
    ntfs-3g \
    e2fsprogs \
    parted \
    gdisk \
    util-linux \
    kmod \
    kpartx \
    wimtools \
    xfsprogs \
    xfsdump \
    dosfstools \
    rsync \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /var/lib/p2v/staging

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


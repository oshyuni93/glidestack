import hashlib
import io
import tarfile
import pytest

from app.worker.image_migration import (
    _parse_ovf_xml_bytes,
    detect_guest_os_key,
    extract_ova_disks,
    inspect_source_image,
    parse_ova_manifest_text,
    verify_ova_manifest,
)


def test_detect_guest_os_key_mappings():
    assert detect_guest_os_key("Rocky Linux 9.4 (64-bit)") == ("linux", "Linux")
    assert detect_guest_os_key("AlmaLinux 8") == ("linux", "Linux")
    assert detect_guest_os_key("Red Hat Enterprise Linux 9") == ("redhat", "Linux")
    assert detect_guest_os_key("Ubuntu 24.04 LTS") == ("ubuntu", "Linux")
    assert detect_guest_os_key("Debian GNU/Linux 12") == ("debian", "Linux")
    assert detect_guest_os_key("CentOS 7") == ("otherLinux", "Linux")
    assert detect_guest_os_key("SUSE Linux Enterprise Server 15") == ("SLEs", "Linux")
    assert detect_guest_os_key("openSUSE Leap 15.5") == ("openSUSE", "Linux")
    assert detect_guest_os_key("Microsoft Windows Server 2022") == ("windows", "Windows")
    assert detect_guest_os_key("Unknown Appliance") == ("otherLinux", "Linux")


def test_parse_ovf_xml_extracts_os_firmware_cpu_mem_networks():
    ovf_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1"
          xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData"
          xmlns:vmw="http://www.vmware.com/schema/ovf"
          xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1">
  <NetworkSection>
    <Network ovf:name="prod-vlan-100"/>
  </NetworkSection>
  <VirtualSystem ovf:id="web01">
    <OperatingSystemSection ovf:id="100">
      <Description>Rocky Linux 9.4 (64-bit)</Description>
    </OperatingSystemSection>
    <VirtualHardwareSection>
      <Item>
        <rasd:ResourceType>3</rasd:ResourceType>
        <rasd:VirtualQuantity>8</rasd:VirtualQuantity>
      </Item>
      <Item>
        <rasd:ResourceType>4</rasd:ResourceType>
        <rasd:VirtualQuantity>16384</rasd:VirtualQuantity>
      </Item>
      <vmw:Config vmw:key="firmware" vmw:value="efi"/>
    </VirtualHardwareSection>
  </VirtualSystem>
</Envelope>"""
    meta = _parse_ovf_xml_bytes(ovf_xml)
    assert meta["os_description"] == "Rocky Linux 9.4 (64-bit)"
    assert meta["guest_os_key"] == "linux"
    assert meta["os_type"] == "Linux"
    assert meta["firmware"] == "UEFI"
    assert meta["ovf_cpu"] == 8
    assert meta["ovf_memory_mib"] == 16384
    assert meta["ovf_memory_gib"] == 16
    assert meta["networks"] == ["prod-vlan-100"]


def _build_test_ova(ova_path, vmdk_bytes: bytes, tamper_manifest: bool = False):
    ovf_bytes = b"""<Envelope xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:vmw="http://www.vmware.com/schema/ovf">
      <VirtualSystem>
        <OperatingSystemSection><Description>Ubuntu 22.04 LTS</Description></OperatingSystemSection>
        <VirtualHardwareSection>
          <Item><ResourceType>3</ResourceType><VirtualQuantity>4</VirtualQuantity></Item>
          <Item><ResourceType>4</ResourceType><VirtualQuantity>8192</VirtualQuantity></Item>
          <vmw:Config vmw:key="firmware" vmw:value="bios"/>
        </VirtualHardwareSection>
      </VirtualSystem>
    </Envelope>"""
    vmdk_sha = hashlib.sha256(vmdk_bytes).hexdigest()
    if tamper_manifest:
        vmdk_sha = "0" * 64
    mf_bytes = f"SHA256(web01-disk1.vmdk)= {vmdk_sha}\n".encode("utf-8")

    with tarfile.open(ova_path, "w") as tf:
        for name, data in (("web01.ovf", ovf_bytes), ("web01-disk1.vmdk", vmdk_bytes), ("web01.mf", mf_bytes)):
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))


def test_inspect_and_extract_ova_with_manifest_verification(tmp_path):
    valid_ova = tmp_path / "valid.ova"
    _build_test_ova(valid_ova, b"FAKE-VMDK-CONTENT" * 128, tamper_manifest=False)

    inspected = inspect_source_image(str(valid_ova))
    assert inspected["format"] == "ova"
    assert inspected["has_manifest"] is True
    assert len(inspected["disks"]) == 1
    assert inspected["ovf_metadata"]["guest_os_key"] == "ubuntu"
    assert inspected["ovf_metadata"]["firmware"] == "BIOS"
    assert inspected["ovf_metadata"]["ovf_cpu"] == 4
    assert inspected["ovf_metadata"]["ovf_memory_gib"] == 8

    disks, ovf_meta, mf_res = extract_ova_disks(str(valid_ova), str(tmp_path / "ext_ok"))
    assert len(disks) == 1
    assert ovf_meta["guest_os_key"] == "ubuntu"
    assert mf_res["verified"] is True
    assert mf_res["checked_count"] == 1

    # Tampered .mf must fail-gate unless skip_manifest_verify=True
    bad_ova = tmp_path / "bad.ova"
    _build_test_ova(bad_ova, b"FAKE-VMDK-CONTENT" * 128, tamper_manifest=True)
    with pytest.raises(RuntimeError) as exc_info:
        extract_ova_disks(str(bad_ova), str(tmp_path / "ext_bad"), skip_manifest_verify=False)
    assert "OVA_MANIFEST_CHECKSUM_MISMATCH" in str(exc_info.value)

    disks_skip, _, mf_skip = extract_ova_disks(str(bad_ova), str(tmp_path / "ext_skip"), skip_manifest_verify=True)
    assert len(disks_skip) == 1
    assert mf_skip["skipped"] is True

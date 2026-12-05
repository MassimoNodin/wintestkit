from wintestkit.inspector.probe import _dos_path, _walk_mapped_regions


def test_nt_device_path_conversion_prefers_longest_boundary():
    devices = {r"\Device\Disk1": "C:", r"\Device\Disk10": "D:"}
    assert _dos_path(r"\device\disk10\folder\agent.dll", devices) == r"D:\folder\agent.dll"
    assert _dos_path(r"\Device\Disk100\agent.dll", devices) == r"\Device\Disk100\agent.dll"


def test_mapped_region_walk_deduplicates_and_stops_on_invalid_region():
    regions = {
        0: (0, 4096, 0x1000000),
        4096: (4096, 4096, 0x40000),
        8192: (8192, 4096, 0x20000),
        12288: (12288, 0, 0x1000000),
    }
    visited = []

    def name(address):
        visited.append(address)
        return r"C:\Agent.dll" if address == 0 else r"c:\agent.DLL"

    assert _walk_mapped_regions(regions.get, name, 1 << 64) == (r"C:\Agent.dll",)
    assert visited == [0, 4096]

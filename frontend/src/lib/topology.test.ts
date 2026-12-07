import { describe, expect, it } from "vitest";
import { layoutTopology, SIZES } from "./topology";
import type { Network, NetworkMember, NetworkType, PowerState } from "./types";

const member = (
  vm: string,
  ip: string | null,
  opts: { index?: number; power?: PowerState; connected?: boolean } = {},
): NetworkMember => ({
  vm_id: vm.toUpperCase(),
  vm_name: vm,
  power_state: opts.power ?? "on",
  adapter_index: opts.index ?? 0,
  mac: null,
  connected: opts.connected ?? true,
  ip: { address: ip, source: ip ? "dhcp_lease" : "unknown", detail: null },
});

const net = (id: string, type: NetworkType, vms: NetworkMember[]): Network => ({
  id,
  name: id.toUpperCase(),
  type,
  subnet: null,
  netmask: null,
  gateway: null,
  dhcp: false,
  label: null,
  internet: type === "nat" || type === "bridged",
  warning: null,
  vms,
});

// pfSense: WAN op NAT, LAN op VMnet2; daarachter twee VM's. Plus een los intern netwerk.
const LAB: Network[] = [
  net("vmnet2", "custom", [
    member("pfsense", "10.0.0.1", { index: 1 }),
    member("kali", "10.0.0.50"),
    member("win11", null),
  ]),
  net("vmnet3", "nat", [member("pfsense", "192.168.3.10")]),
  net("vmnet9", "custom", [member("los-a", null), member("los-b", null)]),
  net("vmnet1", "hostonly", [member("oud", null, { power: "off" })]),
];

const overlaps = (
  a: { x: number; y: number },
  b: { x: number; y: number },
): boolean =>
  Math.abs(a.x - b.x) < SIZES.vmW && Math.abs(a.y - b.y) < SIZES.vmH;

describe("layoutTopology", () => {
  it("zet een router boven de netwerken erachter", () => {
    const l = layoutTopology(LAB, { onlyActive: true });
    const vm = (id: string) => l.vms.find((v) => v.id === id)!;
    const bus = (id: string) => l.buses.find((b) => b.network.id === id)!;

    expect(vm("PFSENSE").router).toBe(true);
    expect(bus("vmnet3").toHost).toBe(true);
    expect(bus("vmnet2").toHost).toBe(false);
    // NAT -> pfSense -> VMnet2 -> kali/win11
    expect(bus("vmnet3").y).toBeLessThan(vm("PFSENSE").y);
    expect(vm("PFSENSE").y).toBeLessThan(bus("vmnet2").y);
    expect(bus("vmnet2").y).toBeLessThan(vm("KALI").y);
    // De VM's onder een bus liggen binnen die bus.
    for (const id of ["KALI", "WIN11"]) {
      expect(vm(id).x).toBeGreaterThanOrEqual(bus("vmnet2").x1);
      expect(vm(id).x + SIZES.vmW).toBeLessThanOrEqual(bus("vmnet2").x2);
    }
  });

  it("toont alleen actieve VMs en netwerken met VMs", () => {
    const l = layoutTopology(LAB, { onlyActive: true });
    expect(l.buses.map((b) => b.network.id)).not.toContain("vmnet1");
    expect(l.vms.map((v) => v.id)).not.toContain("OUD");

    const all = layoutTopology(LAB, { onlyActive: false });
    expect(all.vms.map((v) => v.id)).toContain("OUD");
    expect(all.hostWires).toHaveLength(2); // NAT en host-only
  });

  it("zet losse netwerken ernaast, zonder lijn naar je pc", () => {
    const l = layoutTopology(LAB, { onlyActive: true });
    const los = l.buses.find((b) => b.network.id === "vmnet9")!;
    expect(los.toHost).toBe(false);
    expect(l.hostWires).toHaveLength(1);
    const hostSide = Math.max(
      ...l.buses.filter((b) => b.network.id !== "vmnet9").map((b) => b.x2),
    );
    expect(los.x1).toBeGreaterThan(hostSide);
  });

  it("niets overlapt en alles past in de tekening", () => {
    const l = layoutTopology(LAB, { onlyActive: false });
    for (const [i, a] of l.vms.entries())
      for (const b of l.vms.slice(i + 1))
        expect(overlaps(a, b), `${a.id}/${b.id}`).toBe(false);
    for (const v of l.vms) {
      expect(v.x + SIZES.vmW).toBeLessThanOrEqual(l.width);
      expect(v.y + SIZES.vmH).toBeLessThanOrEqual(l.height);
    }
  });

  it("labelt lijnen met adapter en IP", () => {
    const l = layoutTopology(LAB, { onlyActive: true });
    const labels = l.wires.map((w) => w.label);
    expect(labels).toContain("eth1 · 10.0.0.1");
    expect(labels).toContain("eth0 · 192.168.3.10");
    expect(labels).toContain("eth0"); // win11 zonder IP
  });

  it("tekent een tweede verbinding naar een netwerk elders als extra lijn", () => {
    const nets = [
      net("vmnet0", "bridged", [
        member("a", null),
        member("b", null, { index: 0 }),
      ]),
      net("vmnet3", "nat", [member("b", null, { index: 1 })]),
    ];
    const l = layoutTopology(nets, { onlyActive: true });
    // b hangt onder bridged (eerst), en heeft een extra lijn naar NAT.
    const extra = l.wires.filter((w) => w.extra);
    expect(extra).toHaveLength(1);
    expect(extra[0].networkId).toBe("vmnet3");
    // Geen dubbele gewone lijnen.
    expect(l.wires.filter((w) => !w.extra)).toHaveLength(2);
  });

  it("zelf getekende verbindingen, en verborgen als een VM niet getoond wordt", () => {
    const links = [
      { id: "aaaaaaaaaaaa", a: "KALI", b: "LOS-A", label: "Tailscale" },
      { id: "bbbbbbbbbbbb", a: "KALI", b: "OUD", label: "VPN" },
    ];
    const l = layoutTopology(LAB, { onlyActive: true, links });
    expect(l.links.map((x) => x.id)).toEqual(["aaaaaaaaaaaa"]);
    expect(l.links[0].d).toMatch(/^M [\d.]+ [\d.]+ C /);
    expect(l.hiddenLinks.map((x) => x.id)).toEqual(["bbbbbbbbbbbb"]);
  });

  it("leeg: geen pc-box en een kleine tekening", () => {
    const l = layoutTopology([], { onlyActive: true });
    expect(l.host).toBeNull();
    expect(l.vms).toEqual([]);
  });
});

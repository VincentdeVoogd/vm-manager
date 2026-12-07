// Topologie: netwerken en VM's als tekening schikken (zonder DOM, dus testbaar).
//
// Idee: een boom van boven naar onder.
//   Jouw pc
//     └ netwerken met een uitgang naar je pc (Bridged, NAT, Host-only)
//         └ VM's op dat netwerk
//             └ netwerken achter een VM met meerdere adapters (die VM is een "router")
//                 └ VM's daarop, enz.
// Netwerken zonder weg naar je pc (bv. een intern VMnet zonder router) komen als losse
// bomen ernaast. Een VM staat maar één keer in de tekening; extra verbindingen (bv. een VM
// die op twee netwerken onder je pc hangt) worden als extra lijn getekend.
//
// Breedtes: elke deelboom is zo breed als zijn kinderen samen ("tidy tree"), zodat niets
// overlapt. Een netwerk is een horizontale "bus" over de volle breedte van zijn deelboom.

import type { Network, NetworkMember, NetworkType, PowerState } from "./types";
import { isRunning } from "./format";

export const SIZES = {
  vmW: 200,
  vmH: 58,
  gapX: 28,
  busToVm: 64, // van de bus tot de bovenkant van een VM
  vmToBus: 76, // van de onderkant van een router tot de bus eronder
  busLabelW: 250, // minimale busbreedte, zodat het label past
  hostW: 260,
  hostH: 64,
  hostToBus: 120,
  margin: 32,
  islandGap: 72,
} as const;

export interface TopoLinkRef {
  id: string;
  a: string;
  b: string;
  label: string;
}

export interface Attachment {
  networkId: string;
  adapterIndex: number;
  ip: string | null;
}

export interface VmBox {
  id: string;
  name: string;
  powerState: PowerState;
  router: boolean;
  attachments: Attachment[];
  x: number; // linksboven
  y: number;
}

export interface Bus {
  network: Network;
  x1: number;
  x2: number;
  y: number;
  /** Heeft een uitgang naar je pc (Bridged/NAT/Host-only). */
  toHost: boolean;
}

export interface Wire {
  /** SVG-pad (orthogonaal of met een bocht). */
  d: string;
  networkId: string;
  type: NetworkType;
  label: string | null;
  labelX: number;
  labelY: number;
  /** Label links (end) of rechts (start) van de lijn. */
  anchor: "start" | "end";
  extra: boolean; // tweede verbinding naar een netwerk dat elders in de boom staat
}

export interface HostWire {
  d: string;
  type: NetworkType;
  label: string;
  labelX: number;
  labelY: number;
}

export interface LinkCurve {
  id: string;
  label: string;
  d: string;
  labelX: number;
  labelY: number;
}

export interface TopologyLayout {
  width: number;
  height: number;
  host: { x: number; y: number; w: number; h: number } | null;
  buses: Bus[];
  vms: VmBox[];
  wires: Wire[];
  hostWires: HostWire[];
  links: LinkCurve[];
  /** Zelf getekende verbindingen naar een VM die nu niet getoond wordt. */
  hiddenLinks: TopoLinkRef[];
}

const HOST_TYPES: NetworkType[] = ["bridged", "nat", "hostonly"];
const TYPE_ORDER: Record<NetworkType, number> = {
  bridged: 0,
  nat: 1,
  hostonly: 2,
  custom: 3,
  lansegment: 4,
};

function visibleMembers(n: Network, onlyActive: boolean): NetworkMember[] {
  return n.vms.filter(
    (m) => m.connected && (!onlyActive || isRunning(m.power_state)),
  );
}

function byNetworkOrder(a: Network, b: Network): number {
  return (
    TYPE_ORDER[a.type] - TYPE_ORDER[b.type] ||
    a.name.localeCompare(b.name, "nl", { numeric: true })
  );
}

type TreeNet = {
  kind: "net";
  network: Network;
  children: TreeVm[];
  width: number;
};
type TreeVm = {
  kind: "vm";
  vm: VmBox;
  via: Attachment;
  children: TreeNet[];
  width: number;
};

export function layoutTopology(
  networks: Network[],
  opts: { onlyActive: boolean; links?: TopoLinkRef[] },
): TopologyLayout {
  const S = SIZES;

  // ---- 1. Wie hangt waar aan ----
  const nets = networks
    .filter((n) => visibleMembers(n, opts.onlyActive).length > 0)
    .sort(byNetworkOrder);
  const netById = new Map(nets.map((n) => [n.id, n]));
  const vms = new Map<string, VmBox>();
  for (const n of nets) {
    for (const m of visibleMembers(n, opts.onlyActive)) {
      let vm = vms.get(m.vm_id);
      if (!vm) {
        vm = {
          id: m.vm_id,
          name: m.vm_name,
          powerState: m.power_state,
          router: false,
          attachments: [],
          x: 0,
          y: 0,
        };
        vms.set(m.vm_id, vm);
      }
      // Twee adapters op hetzelfde netwerk: één lijn, met het eerste IP dat we kennen.
      const same = vm.attachments.find((a) => a.networkId === n.id);
      if (same) same.ip ??= m.ip.address;
      else
        vm.attachments.push({
          networkId: n.id,
          adapterIndex: m.adapter_index,
          ip: m.ip.address,
        });
    }
  }
  for (const vm of vms.values()) {
    vm.attachments.sort((a, b) => a.adapterIndex - b.adapterIndex);
    vm.router = vm.attachments.length > 1;
  }

  // ---- 2. Boom opbouwen (breedte-eerst vanaf de netwerken met een uitgang) ----
  const placedNet = new Set<string>();
  const placedVm = new Set<string>();
  const membersOf = (n: Network) =>
    [...new Set(visibleMembers(n, opts.onlyActive).map((m) => m.vm_id))]
      .map((id) => vms.get(id)!)
      // Routers eerst (hun deelboom loopt verder naar onder), dan op naam.
      .sort(
        (a, b) =>
          Number(b.router) - Number(a.router) ||
          a.name.localeCompare(b.name, "nl"),
      );

  function grow(roots: Network[]): TreeNet[] {
    const trees: TreeNet[] = [];
    const queue: TreeNet[] = [];
    for (const n of roots) {
      if (placedNet.has(n.id)) continue;
      placedNet.add(n.id);
      const t: TreeNet = { kind: "net", network: n, children: [], width: 0 };
      trees.push(t);
      queue.push(t);
    }
    while (queue.length) {
      const t = queue.shift()!;
      for (const vm of membersOf(t.network)) {
        if (placedVm.has(vm.id)) continue;
        placedVm.add(vm.id);
        const via = vm.attachments.find((a) => a.networkId === t.network.id)!;
        const tv: TreeVm = { kind: "vm", vm, via, children: [], width: 0 };
        t.children.push(tv);
        for (const a of vm.attachments) {
          const next = netById.get(a.networkId);
          if (!next || placedNet.has(next.id)) continue;
          placedNet.add(next.id);
          const child: TreeNet = {
            kind: "net",
            network: next,
            children: [],
            width: 0,
          };
          tv.children.push(child);
          queue.push(child);
        }
      }
    }
    return trees;
  }

  const hostRoots = grow(nets.filter((n) => HOST_TYPES.includes(n.type)));
  // Losse eilanden: per keer één netwerk als nieuwe wortel (de rest volgt via routers).
  const islands: TreeNet[] = [];
  for (const n of nets) if (!placedNet.has(n.id)) islands.push(...grow([n]));

  // ---- 3. Breedtes (van onder naar boven) ----
  function measureNet(t: TreeNet): number {
    const kids = t.children.reduce((sum, c) => sum + measureVm(c), 0);
    const gaps = Math.max(0, t.children.length - 1) * S.gapX;
    t.width = Math.max(S.busLabelW, kids + gaps);
    return t.width;
  }
  function measureVm(t: TreeVm): number {
    const kids = t.children.reduce((sum, c) => sum + measureNet(c), 0);
    const gaps = Math.max(0, t.children.length - 1) * S.gapX;
    t.width = Math.max(S.vmW, kids + gaps);
    return t.width;
  }
  [...hostRoots, ...islands].forEach(measureNet);

  // ---- 4. Posities ----
  const buses: Bus[] = [];
  const wires: Wire[] = [];
  const busOf = new Map<string, Bus>();
  const treeEdges = new Set<string>(); // "vmId|netwerkId" al getekend als boomlijn
  const hostTop = S.margin;
  const rootBusY = hostRoots.length
    ? hostTop + S.hostH + S.hostToBus
    : S.margin + 24;

  function placeNet(t: TreeNet, left: number, y: number, toHost: boolean) {
    const bus: Bus = {
      network: t.network,
      x1: left,
      x2: left + t.width,
      y,
      toHost,
    };
    buses.push(bus);
    busOf.set(t.network.id, bus);
    const used =
      t.children.reduce((s, c) => s + c.width, 0) +
      Math.max(0, t.children.length - 1) * S.gapX;
    let x = left + (t.width - used) / 2;
    for (const c of t.children) {
      placeVm(c, x, y + S.busToVm, t.network);
      x += c.width + S.gapX;
    }
  }
  function placeVm(t: TreeVm, left: number, top: number, parent: Network) {
    const vm = t.vm;
    vm.x = left + (t.width - S.vmW) / 2;
    vm.y = top;
    const cx = vm.x + S.vmW / 2;
    treeEdges.add(`${vm.id}|${parent.id}`);
    for (const c of t.children) treeEdges.add(`${vm.id}|${c.network.id}`);
    wires.push({
      d: `M ${cx} ${top - S.busToVm} V ${top}`,
      networkId: parent.id,
      type: parent.type,
      label: attachmentLabel(t.via),
      labelX: cx + 8,
      labelY: top - S.busToVm / 2,
      anchor: "start",
      extra: false,
    });
    const busY = top + S.vmH + S.vmToBus;
    const used =
      t.children.reduce((s, c) => s + c.width, 0) +
      Math.max(0, t.children.length - 1) * S.gapX;
    let x = left + (t.width - used) / 2;
    const n = t.children.length;
    t.children.forEach((c, i) => {
      placeNet(c, x, busY, false);
      // Uit de onderkant van de router, verspreid als er meerdere netwerken onder hangen.
      const from =
        cx +
        (n > 1 ? (i - (n - 1) / 2) * Math.min(40, (S.vmW - 40) / (n - 1)) : 0);
      const busMid = Math.min(Math.max(from, x + 12), x + c.width - 12);
      const a = vm.attachments.find((att) => att.networkId === c.network.id)!;
      wires.push({
        d: elbow(from, top + S.vmH, busMid, busY),
        networkId: c.network.id,
        type: c.network.type,
        label: attachmentLabel(a),
        // Bij meerdere netwerken: linkerhelft links van de lijn, rest rechts (geen overlap).
        labelX: n > 1 && i < (n - 1) / 2 ? from - 8 : from + 8,
        labelY: top + S.vmH + 20,
        anchor: n > 1 && i < (n - 1) / 2 ? "end" : "start",
        extra: false,
      });
      x += c.width + S.gapX;
    });
  }

  let left = S.margin;
  for (const t of hostRoots) {
    placeNet(t, left, rootBusY, true);
    left += t.width + S.gapX * 2;
  }
  const hostSpan = hostRoots.length
    ? { x1: S.margin, x2: left - S.gapX * 2 }
    : null;
  if (hostRoots.length && islands.length) left += S.islandGap - S.gapX * 2;
  for (const t of islands) {
    placeNet(t, left, rootBusY, false);
    left += t.width + S.gapX * 2;
  }

  // ---- 5. Extra verbindingen (VM naar een netwerk dat elders in de boom staat) ----
  for (const vm of vms.values()) {
    for (const a of vm.attachments) {
      const bus = busOf.get(a.networkId);
      if (!bus || treeEdges.has(`${vm.id}|${a.networkId}`)) continue;
      const fromX = vm.x + S.vmW - 18;
      const above = bus.y < vm.y;
      const fromY = above ? vm.y : vm.y + S.vmH;
      const toX = Math.min(Math.max(fromX, bus.x1 + 12), bus.x2 - 12);
      wires.push({
        d: curve(fromX, fromY, toX, bus.y),
        networkId: a.networkId,
        type: bus.network.type,
        label: attachmentLabel(a),
        labelX: fromX + 8,
        labelY: above ? fromY - 14 : fromY + 22,
        anchor: "start",
        extra: true,
      });
    }
  }
  // ---- 6. Jouw pc bovenaan, met lijnen naar de netwerken met een uitgang ----
  let host: TopologyLayout["host"] = null;
  const hostWires: HostWire[] = [];
  if (hostSpan) {
    // Boven het midden van de netwerken die naar je pc gaan (niet van de hele breedte).
    const centers = hostRoots.map((t) => {
      const b = busOf.get(t.network.id)!;
      return (b.x1 + b.x2) / 2;
    });
    const hx = Math.max(
      hostSpan.x1,
      (Math.min(...centers) + Math.max(...centers)) / 2 - S.hostW / 2,
    );
    host = { x: hx, y: hostTop, w: S.hostW, h: S.hostH };
    const roots = hostRoots.map((t) => busOf.get(t.network.id)!);
    roots.forEach((bus, i) => {
      const n = roots.length;
      const from =
        hx +
        S.hostW / 2 +
        (n > 1
          ? (i - (n - 1) / 2) * Math.min(48, (S.hostW - 60) / (n - 1))
          : 0);
      const to = Math.min(
        Math.max((bus.x1 + bus.x2) / 2, bus.x1 + 20),
        bus.x2 - 20,
      );
      hostWires.push({
        d: elbow(from, hostTop + S.hostH, to, bus.y),
        type: bus.network.type,
        label: bus.network.type === "hostonly" ? "alleen je pc" : "internet",
        labelX: to + 8,
        labelY: hostTop + S.hostH + S.hostToBus / 2 + 16,
      });
    });
  }

  // ---- 7. Zelf getekende verbindingen ----
  const links: LinkCurve[] = [];
  const hiddenLinks: TopoLinkRef[] = [];
  for (const l of opts.links ?? []) {
    const a = vms.get(l.a);
    const b = vms.get(l.b);
    if (!a || !b) {
      hiddenLinks.push(l);
      continue;
    }
    links.push(linkCurve(l, a, b));
  }

  const all = [...vms.values()];
  const width =
    Math.max(
      left - S.gapX * 2,
      ...all.map((v) => v.x + S.vmW),
      host ? host.x + host.w : 0,
    ) + S.margin;
  const height =
    Math.max(
      rootBusY,
      ...all.map((v) => v.y + S.vmH),
      ...buses.map((b) => b.y),
    ) +
    S.margin +
    24;
  return {
    width,
    height,
    host,
    buses,
    vms: all,
    wires,
    hostWires,
    links,
    hiddenLinks,
  };
}

function attachmentLabel(a: Attachment): string | null {
  return a.ip ? `eth${a.adapterIndex} · ${a.ip}` : `eth${a.adapterIndex}`;
}

/** Recht naar beneden, of met twee afgeronde bochten als x verschilt. */
function elbow(x1: number, y1: number, x2: number, y2: number): string {
  if (Math.abs(x1 - x2) < 1) return `M ${x1} ${y1} V ${y2}`;
  const mid = (y1 + y2) / 2;
  const r = Math.min(10, Math.abs(x2 - x1) / 2, Math.abs(mid - y1));
  const dir = x2 > x1 ? 1 : -1;
  return [
    `M ${x1} ${y1}`,
    `V ${mid - r}`,
    `Q ${x1} ${mid} ${x1 + dir * r} ${mid}`,
    `H ${x2 - dir * r}`,
    `Q ${x2} ${mid} ${x2} ${mid + r}`,
    `V ${y2}`,
  ].join(" ");
}

function curve(x1: number, y1: number, x2: number, y2: number): string {
  const dy = (y2 - y1) / 2;
  return `M ${x1} ${y1} C ${x1} ${y1 + dy} ${x2} ${y2 - dy} ${x2} ${y2}`;
}

function linkCurve(l: TopoLinkRef, a: VmBox, b: VmBox): LinkCurve {
  const { vmW, vmH } = SIZES;
  // Van zijkant naar zijkant, met een boog naar boven zodat hij niet door de bussen loopt.
  const [left, right] = a.x <= b.x ? [a, b] : [b, a];
  const x1 = left.x + vmW;
  const y1 = left.y + vmH / 2;
  const x2 = right.x;
  const y2 = right.y + vmH / 2;
  if (x2 > x1 + 40) {
    const lift = Math.min(120, 30 + Math.abs(x2 - x1) / 6);
    const top = Math.min(y1, y2) - lift;
    return {
      id: l.id,
      label: l.label,
      d: `M ${x1} ${y1} C ${x1 + 60} ${top} ${x2 - 60} ${top} ${x2} ${y2}`,
      labelX: (x1 + x2) / 2,
      labelY: top + lift * 0.25,
    };
  }
  // Boven elkaar: via de rechterkant.
  const rx = Math.max(left.x, right.x) + vmW;
  const ys = [a.y + vmH / 2, b.y + vmH / 2];
  return {
    id: l.id,
    label: l.label,
    d: `M ${rx} ${ys[0]} C ${rx + 90} ${ys[0]} ${rx + 90} ${ys[1]} ${rx} ${ys[1]}`,
    labelX: rx + 70,
    labelY: (ys[0] + ys[1]) / 2,
  };
}

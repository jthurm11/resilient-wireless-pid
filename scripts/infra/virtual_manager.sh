#!/usr/bin/env bash
# scripts/infra/virtual_manager.sh
# Unified orchestrator for Docker and Proxmox LXC distributed control mock testbeds.
# Manages dual-node network topologies, systemd services, and container lifecycles.

set -Eeuo pipefail

YW="\033[33m"
BL="\033[36m"
RD="\033[01;31m"
GN="\033[1;92m"
CL="\033[m"
BOLD="\033[1m"
TAB="  "

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd || echo "")"
TARGET_DIR="/opt/resilient-wireless-pid"
COMPOSE_FILE="${REPO_ROOT}/deploy/docker/docker-compose.yml"

SHOW_HEADER=true
TARGET=""
ACTION=""
TARGET_BRANCH="main"

header_info() {
  if [ "$SHOW_HEADER" = false ]; then return; fi
  cat <<"EOF"
    ____            _ _ _            __     ____  ________ 
   / __ \___  _____(_) (_)__  ____  / /_   / __ \/  _/ __ \
  / /_/ / _ \/ ___/ / / / _ \/ __ \/ __/  / /_/ // // / / / 
 / _, _/  __(__  ) / / /  __/ / / / /_   / ____// // /_/ / 
/_/ |_|\___/____/_/_/_/\___/_/ /_/\__/  /_/   /___/_____/  
                                                           
EOF
  echo -e "${BL}${BOLD}Distributed Control System - Mock Testbed Manager${CL}\n"
}

print_usage() {
  cat <<EOF
Usage: $0 [docker|lxc|lxc-guest] {create|destroy|status|sync} [options] [branch]

Commands:
  create          Build and deploy multi-node testbed containers and networks
  destroy         Purge testbed containers, bridges, and virtual volumes
  status          Interrogate running testbed node health and interfaces
  sync            Synchronize local workspace with upstream changes

Positional Arguments:
  backend         Target runtime: 'docker', 'lxc' (hypervisor), or 'lxc-guest' (autodetected if omitted)

Options:
  -h, --help      Display this help message and exit
  -q, --no-header Suppress ASCII header display
EOF
}

msg_info()  { echo -ne "${TAB}${YW}[INFO]${CL} $1..."; }
msg_ok()    { echo -e "\r\033[K${TAB}${GN}[OK]${CL} $1"; }
msg_error() { echo -e "\r\033[K${TAB}${RD}[ERROR]${CL} $1"; exit 1; }

parse_cli_arguments() {
  for arg in "$@"; do
    case "$arg" in
      -h|--help)
        header_info
        print_usage
        exit 0
        ;;
      -q|--no-header)
        SHOW_HEADER=false
        ;;
      docker|lxc|lxc-guest)
        TARGET="$arg"
        ;;
      create|destroy|status|sync)
        ACTION="$arg"
        ;;
      -*)
        msg_error "Unknown argument: '$arg'. Run '$0 --help' for usage."
        ;;
      *)
        # Assign unmatched positional arguments to branch if syncing
        if [ "$ACTION" == "sync" ]; then
            TARGET_BRANCH="${arg:-main}"
        else
            msg_error "Unknown argument: '$arg'. Run '$0 --help' for usage."
        fi
        ;;
    esac
  done

  if [ -z "$ACTION" ]; then
    header_info
    print_usage
    exit 1
  fi
}

resolve_repository_workspace() {
  # Ensures docker-compose.yml and manifests are available on host.
  if [ ! -f "${REPO_ROOT}/deploy/docker/docker-compose.yml" ]; then
    msg_info "Workspace missing locally. Cloning repository into ${TARGET_DIR}"
    if [ ! -d "$TARGET_DIR" ]; then
      git clone https://github.com/jthurm11/resilient-wireless-pid.git "$TARGET_DIR" >/dev/null 2>&1
    fi
    REPO_ROOT="$TARGET_DIR"
    COMPOSE_FILE="${REPO_ROOT}/deploy/docker/docker-compose.yml"
    msg_ok "Repository ready at ${REPO_ROOT}"
  fi
}

auto_detect_target() {
  # First Check: Are we executing directly inside an LXC guest container?
  local is_lxc_guest=false

  # Check standard virtual container indicators and the anchored environment variable
  if [ "${DCS_ENV:-}" = "proxmox_lxc" ]; then
    is_lxc_guest=true
  elif command -v systemd-detect-virt >/dev/null 2>&1 && [ "$(systemd-detect-virt --container)" = "lxc" ]; then
    is_lxc_guest=true
  elif [ -f /proc/1/environ ] && grep -qa "container=lxc" /proc/1/environ 2>/dev/null; then
    is_lxc_guest=true
  fi

  if [ "$is_lxc_guest" = true ]; then
    TARGET="lxc-guest"
    return
  fi

  # Hypervisor / Host Subsystem Detection
  local has_pve=false
  local has_docker=false

  if [[ "$(id -u)" -eq 0 ]] && command -v pct >/dev/null 2>&1 && command -v pvesm >/dev/null 2>&1; then
    has_pve=true
  fi

  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    has_docker=true
  fi

  if [ "$has_pve" = true ] && [ "$has_docker" = false ]; then
    TARGET="lxc"
  elif [ "$has_pve" = false ] && [ "$has_docker" = true ]; then
    if ! docker info >/dev/null 2>&1; then
      msg_error "Docker is installed but daemon is not running."
    fi
    TARGET="docker"
  elif [ "$has_pve" = true ] && [ "$has_docker" = true ]; then
    if [ -t 0 ]; then
      echo -e "${YW}${BOLD}Ambiguous Environment:${CL} Both Proxmox VE and Docker subsystems detected."
      read -rp "Select target environment [lxc/docker]: " choice
      case "$choice" in
        lxc|docker) TARGET="$choice" ;;
        *) msg_error "Invalid selection. Aborting." ;;
      esac
    else
      msg_error "Both Proxmox and Docker detected in non-interactive shell. Specify target explicitly."
    fi
  else
    if [ -t 0 ]; then
      echo -e "${YW}${BOLD}Target Unknown:${CL} Neither Proxmox nor active Docker could be verified."
      read -rp "Manually select backend [lxc/docker]: " choice
      case "$choice" in
        lxc|docker) TARGET="$choice" ;;
        *) msg_error "Invalid selection. Aborting." ;;
      esac
    else
      msg_error "No supported backend (Proxmox VE or Docker) detected. Aborting."
    fi
  fi
}

create_docker() {
  # Deploys Docker Compose multi-container pods and network topology.
  echo -e "${BOLD}Provisioning Docker Mock Pods & Network Topology...${CL}"
  msg_info "Building container images and initializing dcs_net bridge"
  docker compose -f "$COMPOSE_FILE" up -d --build >/dev/null 2>&1
  msg_ok "All Docker nodes online"

  echo -e "\n${GN}${BOLD}Docker Mock Testbed Ready.${CL}"
  echo -e "${TAB}${BOLD}dcs-ctrl-node: ${CL} 10.10.10.1 (UI: http://127.0.0.1:5050 | Grafana: http://127.0.0.1:3000)"
  echo -e "${TAB}${BOLD}dcs-plant-node:${CL} 10.10.10.2 (UDP Socket: 5005)\n"
}

destroy_docker() {
  # Stops and purges Docker Compose containers, bridges, and volumes.
  echo -e "${BOLD}Tearing down Docker Mock Stack...${CL}"
  msg_info "Stopping containers and deleting virtual interfaces"
  docker compose -f "$COMPOSE_FILE" down -v >/dev/null 2>&1
  msg_ok "Docker testbed destroyed"
}

status_docker() {
  # Queries process status of running Docker Compose services.
  echo -e "${BOLD}Docker Infrastructure Status:${CL}\n"
  docker compose -f "$COMPOSE_FILE" ps
}

sync_docker() {
  # Synchronizes host repository and rebuilds Docker Compose stack.
  echo -e "${BOLD}Synchronizing Docker Environment to '${TARGET_BRANCH}'...${CL}"
  cd "$REPO_ROOT" || msg_error "Repository root not found."

  msg_info "Fetching and checking out ${TARGET_BRANCH}"
  git fetch origin >/dev/null 2>&1
  git checkout "$TARGET_BRANCH" >/dev/null 2>&1
  git pull origin "$TARGET_BRANCH" >/dev/null 2>&1
  msg_ok "Host repository synchronized"

  msg_info "Rebuilding Docker containers"
  docker compose -f "$COMPOSE_FILE" up -d --build >/dev/null 2>&1
  msg_ok "Docker stack rebuilt and active"
}

pve_check_storage() {
  # Selects available Proxmox storage pool for container volume provisioning.
  STORAGE="local-lvm"
  if ! pvesm status -storage "$STORAGE" &>/dev/null; then
    STORAGE="local"
  fi
}

pve_configure_kernel() {
  # Loads and persists Linux Traffic Control kernel queuing modules.
  msg_info "Configuring host kernel modules for traffic control"
  local modules=("sch_netem" "cls_u32" "ifb" "sch_tbf" "sch_prio")
  for mod in "${modules[@]}"; do
    modprobe "$mod" 2>/dev/null || true
    if ! grep -q "^${mod}$" /etc/modules-load.d/modules.conf 2>/dev/null; then
      echo "$mod" >> /etc/modules-load.d/modules.conf
    fi
  done
  msg_ok "Kernel modules active and persistent"
}

pve_configure_network() {
  # Configures isolated Linux bridge for inter-node control datagrams.
  msg_info "Detecting or provisioning isolated DCS bridge"
  local existing_bridge
  existing_bridge=$(awk '/^iface vmbr/ { iface=$2 } /DCS traffic/ { print iface; exit }' /etc/network/interfaces)

  if [ -n "$existing_bridge" ]; then
    DCS_BRIDGE="$existing_bridge"
    msg_ok "Found existing isolated DCS bridge: $DCS_BRIDGE"
  else
    local max_vmbr
    max_vmbr=$(grep -oP '^iface vmbr\K\d+' /etc/network/interfaces | sort -nr | head -n 1)
    if [ -z "$max_vmbr" ]; then
       max_vmbr=-1
    fi
    DCS_BRIDGE="vmbr$((max_vmbr + 1))"

    cat <<EOF >> /etc/network/interfaces

auto $DCS_BRIDGE
iface $DCS_BRIDGE inet manual
        bridge-ports none
        bridge-stp off
        bridge-fd 0
# Internal testing bridge for DCS traffic
EOF

    if command -v ifreload >/dev/null 2>&1; then
      ifreload -a
    else
      systemctl restart networking
    fi
    msg_ok "Created bridge $DCS_BRIDGE"
  fi
}

pve_fetch_template() {
  # Downloads latest Debian standard LXC appliance template if missing.
  msg_info "Verifying Debian 13 template"
  pveam update >/dev/null 2>&1
  TEMPLATE=$(pveam available -section system | awk '{print $2}' | grep "debian-13-standard" | head -n 1 || true)
  if [ -z "$TEMPLATE" ]; then
    TEMPLATE=$(pveam available -section system | awk '{print $2}' | grep "debian" | sort -V | tail -n 1)
  fi
  if [ ! -f "/var/lib/vz/template/cache/${TEMPLATE}" ]; then
    pveam download local "$TEMPLATE" >/dev/null 2>&1
  fi
  msg_ok "Appliance template ready: ${TEMPLATE}"
}

pve_create_container() {
  # Instantiates and starts a privileged LXC container (required for nested Docker and tc netem)
  # attached to vmbr0 and ${DCS_BRIDGE}.
  # Args: $1 (ctid), $2 (hostname), $3 (internal_ip)
  local ctid="$1"
  local hostname="$2"
  local internal_ip="$3"

  if pct status "$ctid" &>/dev/null; then
    msg_info "Destroying existing instance of CT ${ctid}"
    pct stop "$ctid" &>/dev/null || true
    pct destroy "$ctid" &>/dev/null
    msg_ok "Removed prior CT ${ctid}"
  fi

  msg_info "Instantiating CT ${ctid} (${hostname})"
  pct create "$ctid" "local:vztmpl/${TEMPLATE}" \
    --ostype debian \
    --hostname "$hostname" \
    --cores 2 \
    --memory 2048 \
    --swap 512 \
    --features nesting=1,keyctl=1 \
    --net0 name=eth0,bridge=vmbr0,ip=dhcp \
    --net1 name=wlan0,bridge=${DCS_BRIDGE},ip="${internal_ip}/24" \
    --storage "$STORAGE" \
    --rootfs volume="${STORAGE}:8" \
    --unprivileged 0 >/dev/null 2>&1

  pct start "$ctid" >/dev/null 2>&1
  msg_ok "Container CT ${ctid} (${hostname}) started"
}

pve_install_base_pkgs() {
  # Installs Python toolchains and network utilities inside target container.
  # Args: $1 (ctid)
  local ctid="$1"
  msg_info "Installing POSIX utilities & Python on CT ${ctid}"
  sleep 2
  pct exec "$ctid" -- bash -c "export DEBIAN_FRONTEND=noninteractive && \
    apt-get update -y >/dev/null && \
    apt-get install -y --no-install-recommends \
      iproute2 iperf3 iputils-ping python3 python3-pip python3-venv rsync \
      build-essential git curl ca-certificates gnupg >/dev/null 2>&1"
  msg_ok "Toolchains ready on CT ${ctid}"
}

pve_install_docker() {
  # Provisions official Docker CE repository and runtime inside container.
  # Args: $1 (ctid)
  local ctid="$1"
  msg_info "Configuring Docker Engine inside CT ${ctid}"
  pct exec "$ctid" -- bash -c "export DEBIAN_FRONTEND=noninteractive && \
    install -m 0755 -d /etc/apt/keyrings && \
    curl -fsSL https://download.docker.com/linux/debian/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg --yes >/dev/null 2>&1 && \
    chmod a+r /etc/apt/keyrings/docker.gpg && \
    echo \"deb [arch=\$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/debian trixie stable\" > /etc/apt/sources.list.d/docker.list && \
    apt-get update -y >/dev/null && \
    apt-get install -y --no-install-recommends \
      docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null 2>&1 && \
    systemctl enable --now docker >/dev/null 2>&1"
  msg_ok "Docker active inside CT ${ctid}"
}

pve_setup_systemd_services() {
  # Configures systemd units and environment markers across LXC containers.
  msg_info "Configuring global environment markers across LXC containers"

  for ctid in 201 202; do
    pct exec "$ctid" -- bash -c '
      echo "DCS_ENV=proxmox_lxc" > /etc/environment
      cat << "EOF" > /etc/profile.d/dcs_env.sh
export DCS_ENV=proxmox_lxc
EOF
      chmod +x /etc/profile.d/dcs_env.sh

      if ! grep -q "DCS_ENV" /root/.bashrc; then
        echo "export DCS_ENV=proxmox_lxc" >> /root/.bashrc
      fi

      if [ -f /opt/resilient-wireless-pid/.venv/bin/activate ]; then
        if ! grep -q "DCS_ENV" /opt/resilient-wireless-pid/.venv/bin/activate; then
          echo "export DCS_ENV=proxmox_lxc" >> /opt/resilient-wireless-pid/.venv/bin/activate
        fi
      fi
    '
  done
  msg_ok "Environment variables anchored across CT 201 and CT 202"

  msg_info "Deploying systemd service units to LXC containers"

  # CT 202: Plant Node Service
  pct exec 202 -- bash -c "cat << 'EOF' > /etc/systemd/system/dcs-plant.service
[Unit]
Description=DCS Plant Runtime Daemon
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=${TARGET_DIR}
Environment=\"DCS_ENV=proxmox_lxc\"
EnvironmentFile=-/etc/environment
ExecStart=${TARGET_DIR}/.venv/bin/run-plant --mode simulate --host 0.0.0.0 --port 5005
Restart=on-failure
RestartSec=3
KillMode=mixed
KillSignal=SIGTERM
TimeoutStopSec=5s
CPUSchedulingPolicy=rr
CPUSchedulingPriority=80

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now dcs-plant.service >/dev/null 2>&1"

  # CT 201: Controller Node Service
  pct exec 201 -- bash -c "cat << 'EOF' > /etc/systemd/system/dcs-controller.service
[Unit]
Description=DCS Real Time Controller and Orchestrator
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=${TARGET_DIR}
Environment=\"DCS_ENV=proxmox_lxc\"
Environment=\"PYTHONUNBUFFERED=1\"
EnvironmentFile=-/etc/environment
ExecStart=${TARGET_DIR}/.venv/bin/run-controller --enable-ui
Restart=on-failure
RestartSec=5
CPUSchedulingPolicy=rr
CPUSchedulingPriority=85

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now dcs-controller.service >/dev/null 2>&1"

  msg_ok "Systemd daemons deployed and active on CT 201 and CT 202"
}

create_lxc() {
  # Executes sequential deployment of Proxmox LXC containers and environments.
  echo -e "${BOLD}Deploying Native Proxmox LXC Infrastructure...${CL}"
  pve_check_storage
  pve_configure_kernel
  pve_configure_network
  pve_fetch_template

  pve_create_container 201 "dcs-ctrl-node" "10.10.10.1"
  pve_install_base_pkgs 201
  pve_install_docker 201

  pve_create_container 202 "dcs-plant-node" "10.10.10.2"
  pve_install_base_pkgs 202

  msg_info "Configuring application workspace on dcs-ctrl-node (CT 201)"
  pct exec 201 -- bash -c "
    if [ ! -d /opt/resilient-wireless-pid ]; then
      git clone https://github.com/jthurm11/resilient-wireless-pid.git /opt/resilient-wireless-pid >/dev/null 2>&1
    fi
    cd /opt/resilient-wireless-pid
    python3 -m venv .venv
    source .venv/bin/activate
    pip install --upgrade pip >/dev/null 2>&1
    pip install -r requirements.txt >/dev/null 2>&1
    pip install -e . >/dev/null 2>&1
    ./scripts/infra/telemetry_stack.sh create --no-header >/dev/null 2>&1
  "
  msg_ok "Workspace and telemetry running on dcs-ctrl-node"

  msg_info "Configuring application workspace on dcs-plant-node (CT 202)"
  pct exec 202 -- bash -c "
    if [ ! -d /opt/resilient-wireless-pid ]; then
      git clone https://github.com/jthurm11/resilient-wireless-pid.git /opt/resilient-wireless-pid >/dev/null 2>&1
    fi
    cd /opt/resilient-wireless-pid
    python3 -m venv .venv
    source .venv/bin/activate
    pip install --upgrade pip >/dev/null 2>&1
    pip install -r requirements.txt >/dev/null 2>&1
    pip install -e . >/dev/null 2>&1
  "
  msg_ok "Workspace ready on dcs-plant-node"

  pve_setup_systemd_services

  echo -e "\n${GN}${BOLD}Proxmox Testbed Fully Provisioned.${CL}"
  echo -e "${TAB}${BOLD}dcs-ctrl-node: ${CL} CT 201 | wlan0: 10.10.10.1/24"
  echo -e "${TAB}${BOLD}dcs-plant-node:${CL} CT 202 | wlan0: 10.10.10.2/24\n"
}

destroy_lxc() {
  # Stops and purges CT 201 and CT 202 containers from Proxmox host.
  echo -e "${BOLD}Decommissioning Proxmox LXC Testbed...${CL}"
  for ctid in 201 202; do
    if pct status "$ctid" >/dev/null 2>&1; then
      msg_info "Purging container CT ${ctid}"
      pct stop "$ctid" >/dev/null 2>&1 || true
      pct destroy "$ctid" >/dev/null 2>&1
      msg_ok "Destroyed CT ${ctid}"
    fi
  done
  echo -e "\n${GN}${BOLD}LXC testbed completely destroyed.${CL}\n"
}

status_lxc() {
  # Lists active mock containers registered on Proxmox host.
  echo -e "${BOLD}Proxmox LXC Testbed Status:${CL}\n"
  pct list | grep -E "201|202" && echo || echo "No active mock containers found."
  pct exec 201 -- bash -c "/opt/resilient-wireless-pid/scripts/infra/telemetry_stack.sh status --no-header"
}

sync_lxc() {
  # Executed on Proxmox VE hypervisor host
  echo -e "${BOLD}Synchronizing LXC Environment to '${TARGET_BRANCH}'...${CL}"
  local ACTIVE_REPO=""

  if [[ -e "$TARGET_DIR/.git" ]]; then
    ACTIVE_REPO="$TARGET_DIR"
  elif [[ -n "$REPO_ROOT" && -e "$REPO_ROOT/.git" ]]; then
    ACTIVE_REPO="$REPO_ROOT"
  fi

  if [[ -n "$ACTIVE_REPO" ]]; then
    msg_info "Synchronizing host workspace to '${TARGET_BRANCH}'"
    cd "$ACTIVE_REPO" 2>/dev/null
    git fetch origin >/dev/null 2>&1
    git checkout "$TARGET_BRANCH" >/dev/null 2>&1 || msg_error "Checkout failed: $TARGET_BRANCH"
    git pull origin "$TARGET_BRANCH" >/dev/null 2>&1 || msg_error "Pull failed: $TARGET_BRANCH"
    msg_ok "Host workspace synchronized"
  else
    msg_ok "Repository not found on $(hostname). Skipping Host sync."
  fi

  for ctid in 201 202; do
    if pct status "$ctid" 2>/dev/null | grep -q "running"; then
      msg_info "Synchronizing CT ${ctid}"
      pct exec "$ctid" -- bash -c "
        cd /opt/resilient-wireless-pid
        git fetch origin
        git checkout ${TARGET_BRANCH}
        git pull origin ${TARGET_BRANCH}
        source .venv/bin/activate
        pip install -e . --no-deps
      " >/dev/null 2>&1
      msg_ok "CT ${ctid} code updated"

      if [ "$ctid" -eq 201 ]; then
        pct exec 201 -- bash -c "
          systemctl restart dcs-controller.service
          cd /opt/resilient-wireless-pid && ./scripts/infra/telemetry_stack.sh create --no-header
        "
      else
        pct exec 202 -- systemctl restart dcs-plant.service
      fi
      msg_ok "CT ${ctid} daemons reloaded"
    fi
  done
}

sync_lxc_guest() {
  # Executed locally inside an LXC guest container (e.g. via pct enter 201/202)
  echo -e "${BOLD}Synchronizing LXC Guest Environment to '${TARGET_BRANCH}'...${CL}"

  local app_dir="${TARGET_DIR}"
  if [ ! -d "$app_dir" ]; then
    app_dir="$REPO_ROOT"
  fi

  cd "$app_dir" || msg_error "Workspace directory not found: ${app_dir}"

  msg_info "Pulling branch '${TARGET_BRANCH}'"
  git fetch origin >/dev/null 2>&1
  git checkout "$TARGET_BRANCH" >/dev/null 2>&1 || msg_error "Checkout failed: $TARGET_BRANCH"
  git pull origin "$TARGET_BRANCH" >/dev/null 2>&1 || msg_error "Pull failed: $TARGET_BRANCH"
  msg_ok "Repository synchronized"

  if [ -f ".venv/bin/activate" ]; then
    msg_info "Refreshing Python package metadata in .venv"
    # shellcheck source=/dev/null
    source .venv/bin/activate
    pip install -e . --no-deps >/dev/null 2>&1
    msg_ok "Python package metadata updated"
  fi

  # Restart node-specific systemd daemon if present
  if systemctl list-unit-files "dcs-controller.service" --no-pager | grep -q "^dcs-controller.service"; then
    msg_info "Restarting dcs-controller.service"
    systemctl restart dcs-controller.service
    msg_ok "dcs-controller active"

    # Refresh container-local telemetry containers (InfluxDB/Grafana) if script is present
    if [ -f "./scripts/infra/telemetry_stack.sh" ]; then
      msg_info "Ensuring telemetry containers are online"
      ./scripts/infra/telemetry_stack.sh create --no-header >/dev/null 2>&1
      msg_ok "Telemetry stack refreshed"
    fi
  elif systemctl list-unit-files "dcs-plant.service" --no-pager | grep -q "^dcs-plant.service"; then
    msg_info "Restarting dcs-plant.service"
    systemctl restart dcs-plant.service
    msg_ok "dcs-plant active"
  fi

  echo -e "\n${GN}${BOLD}LXC Guest Node Synchronized.${CL}\n"
}

parse_cli_arguments "$@"
header_info

if [ -z "$TARGET" ]; then
  auto_detect_target
fi

# Guard against lifecycle actions running inside the guest container
if [ "$TARGET" = "lxc-guest" ] && [ "$ACTION" != "sync" ]; then
  msg_error "Action '${ACTION}' must be executed from the Proxmox VE hypervisor host, not inside an LXC guest container."
fi

case "${TARGET}:${ACTION}" in
  docker:create)     create_docker ;;
  docker:destroy)    destroy_docker ;;
  docker:status)     status_docker ;;
  docker:sync)       sync_docker ;;
  lxc:create)        create_lxc ;;
  lxc:destroy)       destroy_lxc ;;
  lxc:status)        status_lxc ;;
  lxc:sync)          sync_lxc ;;
  lxc-guest:sync)    sync_lxc_guest ;;
esac
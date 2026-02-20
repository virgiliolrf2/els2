# Elysium | Decentralized AI Swarm Training

![Elysium Architecture](https://mermaid.ink/img/pako:eNqFkt1LwzAQwP-VcE8KdS5J7deDIBsIij44paD1IVtubbFtJEuduu5_N039GIqal9wdv98lObKBhZIICSwrtV4UQhtyPc0aYtekKrExdxkMAdmbTc8PU5zvZ3BPDg6Ou1k7r0tDztS8IxdiZVBbeAjIDPUTaksOvd6rzloUKNsKOzJbC11bxe3kEs1a6YdPZag6w15LEtqRlFo6tZBtdWmvTeivNLM0-0azX2luaf6N5p90Sh16qoXsB7HqyEQpLctGGNU_-QrzUjWi2i1_yewP-R3h_yI7Bcee5LnGXBiUZEcbpvxj4jeP0pEplnnRc-754EGuSwmJ0S16UKOuRZ_Cpm-QgSmwxgwSG0pcirYyGWTN1mqPorlVqv4wtWrzApKlqFY2a91h01LkWnwh2EjUE9U2BhIexq4HJBt4tilnozAOosiPWODHlB958AIJ5eMRj_xxFMT-mMZhxLYevLpjx6OAHfmMRjRkQeiHfuABytLO5mL4y-5Lb98AjLfrHQ?type=png)

> **Democratizing AI Compute**: Train massive models using a swarm of consumer-grade GPUs with hierarchical gradient aggregation, RLHF support, and Byzantine fault tolerance.

---

## 🌎 1. Project Overview

**Elysium** is a distributed computing platform designed to break the monopoly of centralized high-performance computing (HPC) for AI training. It creates a seamless "Swarm" of worker nodes that collaboratively train Machine Learning models (LLMs, Vision, Audio) and perform Reinforcement Learning (RLHF/DPO).

### **Core Value Proposition**
*   **Decentralized Power**: Aggregates thousands of consumer GPUs (RTX 3090/4090) to rival H100 clusters.
*   **Byzantine Fault Tolerance**: Robust against malicious actors via weighted median aggregation and Raft consensus.
*   **Zero-Config Runtime**: "Invisible Runtime" technology automatically provisions Python environments, CUDA drivers, and dependencies.
*   **Advanced Training**: Native support for **RLHF** (PPO), **DPO**, and **ORPO** fine-tuning.
*   **Enterprise Security**: mTLS authentication, secure memory (anti-dumping), and encrypted communication.

---

## 🏗️ 2. System Architecture

Elysium employs a **Hierarchical Federated Learning** architecture with P2P capabilities via `hivemind`.

### **Components Topology**
1.  **Client (SDK/Web)**: Submits jobs, datasets, and monitors progress via Prometheus metrics.
2.  **Master Server**: 
    *   **Orchestrator**: Manages job scheduling and global model weights.
    *   **CA Authority**: Issues short-lived Ed25519 certificates for mTLS.
    *   **Raft Consensus**: High-availability leader election for master nodes.
3.  **Coordinators (Regional)**:
    *   **Aggregation**: Uses `HierarchicalAggregator` with **WAL (Write-Ahead Log)** for zero-data-loss durability.
    *   **Deduplication**: Ensures exactly-once gradient processing.
    *   **Compression**: Adaptive Top-K compression to minimize bandwidth.
4.  **Swarm Workers**:
    *   **Execution**: Runs training steps in isolated subprocesses (`elysium_runner.py`).
    *   **Protection**: `SecureMemory` prevents sensitive data swapping/dumping.
    *   **Resilience**: Circuit breakers and exponential backoff for network stability.

### **Key Flows**
*   **Initialization**: Nodes attest hardware and receive mTLS certificates via `MasterCertificateAuthority`.
*   **Work Stealing**: Workers pull tasks based on capability (VRAM/Compute).
*   **RLHF Loop**: Workers compute rewards and policy gradients using loaded Reward Models.
*   **Aggregation**: `Worker -> Coordinator (Weighted Median) -> Master`.

---

## ⚡ 3. Features & Capabilities

### **Core Functionality**
*   **Universal Training**: 
    *   **LLMs**: Llama 3, Mistral, Gemma (via `els.llm`).
    *   **Vision**: ViT, LLaVA (`els.vision`).
    *   **Audio**: Whisper fine-tuning (`els.audio`).
*   **RLHF & Alignment** (`els.rl`):
    *   **DPO**: Direct Preference Optimization (stable, no reward model needed).
    *   **PPO**: Proximal Policy Optimization for complex reward functions.
    *   **ORPO**: Odds Ratio Preference Optimization.
*   **Invisible Runtime**:
    *   Auto-installs PyTorch with correct CUDA version (`cu118`/`cu121`).
    *   Sandboxed execution environment.

### **Observability & Metrics** (`elysium_metrics.py`)
*   **Prometheus Exporter**: Built-in `/metrics` endpoint.
*   **Tracked Metrics**:
    *   `elysium_training_loss`, `elysium_throughput_samples_per_second`
    *   `elysium_worker_gpu_utilization`, `elysium_p2p_peers_connected`
    *   `elysium_revenue_total_usd`

### **Financial System** (`elysium_bank.py`)
*   **Billing**: Credit-based system (ELYS tokens).
*   **Settlement**: Skeleton for Polygon (USDT) integration.
*   **Privacy**: Decrypted payment info using secure key management.

---

## 🛡️ 4. Security & Resilience

### **Security First Design**
*   **mTLS Everywhere**: All node-to-master communication is authenticated via `elysium_mtls.py`.
*   **Secure Memory**: `elysium_secure_memory.py` uses `VirtualLock` (Windows) / `mlock` (Linux) to keep keys in RAM only.
*   **Secure Storage**: Encrypted local storage for credentials.

### **Fault Tolerance**
*   **Write-Ahead Log (WAL)**: `elysium_wal.py` ensures coordinator state survives crashes.
*   **Circuit Breakers**: `elysium_resilience.py` protects against cascading failures.
*   **Consensus**: `elysium_raft.py` (Ready/Inactive) for master node replication.

---

## 🛠️ 5. Installation & Usage

### **Prerequisites**
*   **OS**: Windows 10/11 (Primary) or Linux (Ubuntu 22.04+).
*   **Hardware**: NVIDIA GPU (8GB+ VRAM recommended).
*   **Python**: 3.10+

### **Running the Master Node**
```bash
# 1. Clone
git clone https://github.com/elysium-net/elysium.git
cd elysium

# 2. Install Deps
pip install -r requirements.txt

# 3. Launch Master (starts API + Dashboard)
python elysium_master.py
# Metrics available at http://localhost:5000/metrics
```

### **Running a Worker Node**
```bash
# 1. Run Node (Auto-provisions runtime)
python elysium_node.py --master_url http://localhost:5000
```

### **Running RLHF Training (Example)**
```python
from elysium_sdk import ElysiumClient

client = ElysiumClient(url="http://localhost:5000")

# Submit DPO Job
client.submit_job(
    type="dpo",
    model="mistralai/Mistral-7B-v0.1",
    dataset="Anthropic/hh-rlhf",
    config={
        "beta": 0.1,
        "learning_rate": 5e-7,
        "max_steps": 1000
    }
)
```

---

## 📂 6. Project Structure

```text
elysium/
├── elysium_master.py       # Central Server (Flask, Scheduler, CA)
├── elysium_node.py         # Worker Agent (Runtime, Process Mgr)
├── elysium_coordinator.py  # Regional Aggregator (WAL, Checkpoints)
├── elysium_runner.py       # Training Subprocess (Isolated)
├── elysium_bank.py         # Billing & Settlements
├── elysium_metrics.py      # Prometheus Observability
├── elysium_wal.py          # Write-Ahead Log Implementation
├── elysium_raft.py         # Consensus Protocol
├── elysium_mtls.py         # Mutual TLS & Certificate Mgmt
├── elysium_resilience.py   # Circuit Breakers & Retries
├── elysium_secure_memory.py # RAM Protection
├── els/                    # ML Library
│   ├── rl.py               # RLHF/DPO/PPO Trainers
│   ├── llm.py              # LLM Fine-tuning
│   ├── vision.py           # Vision Models
│   └── audio.py            # Audio Models
└── website/                # Web Dashboard
``` 

---

## 🔮 7. Roadmap

*   **P2P Swarm**: Fully activate `hivemind` DHT for serverless coordination (Partially implemented in `elysium_bridge.py`).
*   **TEE Support**: Trusted Execution Environments (Intel SGX/NVIDIA Hopper) for privacy.
*   **Mainnet Launch**: Move `elysium_bank.py` from simulation to live Blockchain (Polygon/Solana).

---

> Built with ❤️ for the decentralized future.  
> **Elysium Network**

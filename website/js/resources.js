/* Resources Hub — injected modal system */

(function () {
    // Detect base path: pages inside solutions/ need ../ prefix
    const inSubdir = window.location.pathname.replace(/\\/g, '/').includes('/solutions/');
    const b = inSubdir ? '../' : '';

    /* ── Resources Modal HTML ─────────────────────────────── */
    function buildResourcesModal() {
        return `
<div class="resource-modal">
    <div class="modal-header">
        <div class="modal-title-area">
            <div class="modal-icon">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>
                    <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>
                </svg>
            </div>
            <div>
                <h2 class="modal-title">Resources</h2>
                <p class="modal-subtitle">Documentation, guides, and developer tools</p>
            </div>
        </div>
        <button class="modal-close" aria-label="Close">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <line x1="18" y1="6" x2="6" y2="18"/>
                <line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
        </button>
    </div>

    <div class="modal-body">
        <div class="resources-grid">

            <!-- Learn -->
            <div class="resource-column">
                <h3>
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                        <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>
                        <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>
                    </svg>
                    Learn
                </h3>
                <div class="resource-list">
                    <a href="${b}security.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Data Security <span class="resource-badge">New</span></span>
                            <span class="resource-desc">Privacy levels, encryption, and DP-SGD</span>
                        </span>
                    </a>
                    <a href="${b}docs.html#quickstart" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Quick Start</span>
                            <span class="resource-desc">Launch your first training job in 5 minutes</span>
                        </span>
                    </a>
                    <a href="${b}docs.html#concepts" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Platform Concepts</span>
                            <span class="resource-desc">Swarm training, DePIN, federated compute</span>
                        </span>
                    </a>
                    <a href="${b}pricing.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Billing &amp; Credits</span>
                            <span class="resource-desc">How compute units and pricing work</span>
                        </span>
                    </a>
                    <a href="${b}aboutels.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">About Elysium</span>
                            <span class="resource-desc">Mission, team, and roadmap</span>
                        </span>
                    </a>
                </div>
            </div>

            <!-- Build -->
            <div class="resource-column">
                <h3>
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                        <polyline points="16 18 22 12 16 6"/>
                        <polyline points="8 6 2 12 8 18"/>
                    </svg>
                    Build
                </h3>
                <div class="resource-list">
                    <a href="${b}docs.html#python-sdk" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Python SDK</span>
                            <span class="resource-desc">elysium-sdk reference and examples</span>
                        </span>
                    </a>
                    <a href="${b}docs.html#rest-api" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">REST API</span>
                            <span class="resource-desc">Programmatic access endpoints</span>
                        </span>
                    </a>
                    <a href="${b}api-keys.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">API Keys <span class="resource-badge">New</span></span>
                            <span class="resource-desc">Create and manage auth credentials</span>
                        </span>
                    </a>
                    <a href="#" class="resource-item" data-trigger="solutions">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Solutions Catalog</span>
                            <span class="resource-desc">Architectures for every use case</span>
                        </span>
                    </a>
                </div>
            </div>

            <!-- Tools -->
            <div class="resource-column">
                <h3>
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                        <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>
                    </svg>
                    Tools
                </h3>
                <div class="resource-list">
                    <a href="${b}tcc.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="2" width="16" height="20" rx="2"/><line x1="8" y1="6" x2="16" y2="6"/><line x1="8" y1="10" x2="16" y2="10"/><line x1="8" y1="14" x2="12" y2="14"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Cost Calculator</span>
                            <span class="resource-desc">Compare costs vs AWS and RunPod</span>
                        </span>
                    </a>
                    <a href="${b}download.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Node Client</span>
                            <span class="resource-desc">Earn credits from idle GPU compute</span>
                        </span>
                    </a>
                    <a href="javascript:void(0)" onclick="window.location.href=Elysium.getApiBase()" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Web Dashboard</span>
                            <span class="resource-desc">Manage jobs, keys, and billing</span>
                        </span>
                    </a>
                </div>
            </div>

            <!-- Community -->
            <div class="resource-column">
                <h3>
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
                        <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/>
                        <circle cx="9" cy="7" r="4"/>
                        <path d="M23 21v-2a4 4 0 0 0-3-3.87"/>
                        <path d="M16 3.13a4 4 0 0 1 0 7.75"/>
                    </svg>
                    Community
                </h3>
                <div class="resource-list">
                    <a href="https://discord.gg/elysium" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Discord</span>
                            <span class="resource-desc">Chat with the team and beta users</span>
                        </span>
                    </a>
                    <a href="https://github.com/elysium-network" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">GitHub</span>
                            <span class="resource-desc">Open issues and follow development</span>
                        </span>
                    </a>
                    <a href="${b}contact.html" class="resource-item">
                        <div class="resource-item-icon">
                            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07A19.5 19.5 0 0 1 4.69 13a19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 3.77 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l.91-.91a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 17.18z"/></svg>
                        </div>
                        <span class="resource-content">
                            <span class="resource-heading">Enterprise Support</span>
                            <span class="resource-desc">Talk to our engineering team</span>
                        </span>
                    </a>
                </div>
            </div>

        </div>
    </div>

    <div class="modal-footer">
        <div class="modal-footer-status">
            <span class="modal-status-dot"></span>
            All systems operational
        </div>
        <div class="modal-footer-links">
            <a href="${b}docs.html">Full Docs</a>
            <a href="${b}pricing.html">Pricing</a>
            <a href="${b}contact.html">Contact</a>
        </div>
    </div>
</div>`;
    }

    /* ── Solutions Modal HTML ──────────────────────────────── */
    function buildSolutionsModal() {
        return `
<div class="resource-modal">
    <div class="modal-header">
        <div class="modal-title-area">
            <div class="modal-icon" style="color:#3b82f6; background:rgba(59,130,246,0.1);">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="2" y="3" width="20" height="14" rx="2" ry="2"/>
                    <line x1="8" y1="21" x2="16" y2="21"/>
                    <line x1="12" y1="17" x2="12" y2="21"/>
                </svg>
            </div>
            <div>
                <h2 class="modal-title">Solutions &amp; Use Cases</h2>
                <p class="modal-subtitle">Architectures for every workload</p>
            </div>
        </div>
        <button class="modal-close" aria-label="Close">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <line x1="18" y1="6" x2="6" y2="18"/>
                <line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
        </button>
    </div>
    <div class="modal-body">
        <div class="solutions-grid">
            <div class="solution-card">
                <div class="solution-icon">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a2 2 0 0 1 2 2c0 .74-.4 1.39-1 1.73V7h1a7 7 0 0 1 7 7h1a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1h-1v1a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-1H1a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1h1a7 7 0 0 1 7-7h1V5.73c-.6-.34-1-.99-1-1.73a2 2 0 0 1 2-2z"/></svg>
                </div>
                <h3 class="solution-title">LLM Fine-Tuning</h3>
                <p class="solution-desc">Optimize Llama 3, Mistral, and other foundation models on proprietary data using LoRA/QLoRA.</p>
                <a href="${b}solutions/llm.html" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
            <div class="solution-card" style="--icon-color:#8b5cf6; --icon-bg:rgba(139,92,246,0.1);">
                <div class="solution-icon" style="color:var(--icon-color); background:var(--icon-bg);">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
                </div>
                <h3 class="solution-title">Computer Vision</h3>
                <p class="solution-desc">Distributed training for image classification, segmentation, and generation tasks.</p>
                <a href="solutions.html#computer-vision" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
            <div class="solution-card" style="--icon-color:#f97316; --icon-bg:rgba(249,115,22,0.1);">
                <div class="solution-icon" style="color:var(--icon-color); background:var(--icon-bg);">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/></svg>
                </div>
                <h3 class="solution-title">Serverless Inference</h3>
                <p class="solution-desc">Deploy models to a global edge network for low-latency inference at scale.</p>
                <a href="solutions.html#serverless-inference" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
            <div class="solution-card" style="--icon-color:#10b981; --icon-bg:rgba(16,185,129,0.1);">
                <div class="solution-icon" style="color:var(--icon-color); background:var(--icon-bg);">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"/></svg>
                </div>
                <h3 class="solution-title">Finance &amp; Risk</h3>
                <p class="solution-desc">Fraud detection, Monte Carlo simulations, and NLP pipelines for algorithmic trading.</p>
                <a href="${b}solutions/finance.html" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
            <div class="solution-card" style="--icon-color:#ef4444; --icon-bg:rgba(239,68,68,0.1);">
                <div class="solution-icon" style="color:var(--icon-color); background:var(--icon-bg);">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
                </div>
                <h3 class="solution-title">Healthcare &amp; Pharma</h3>
                <p class="solution-desc">HIPAA-ready federated learning for drug discovery and medical imaging analysis.</p>
                <a href="${b}solutions/healthcare.html" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
            <div class="solution-card" style="--icon-color:#f59e0b; --icon-bg:rgba(245,158,11,0.1);">
                <div class="solution-icon" style="color:var(--icon-color); background:var(--icon-bg);">
                    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 10v6M2 10l10-5 10 5-10 5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/></svg>
                </div>
                <h3 class="solution-title">Education &amp; Research</h3>
                <p class="solution-desc">Affordable large-scale compute for universities, labs, and independent researchers.</p>
                <a href="${b}solutions/education.html" class="solution-link">
                    Explore Architecture
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 12h14"/><path d="M12 5l7 7-7 7"/></svg>
                </a>
            </div>
        </div>
    </div>
</div>`;
    }

    /* ── Inject & Wire Modals ──────────────────────────────── */
    document.addEventListener('DOMContentLoaded', () => {
        // Inject content into existing modal shells (or create if missing)
        let resourcesModal = document.getElementById('resources-modal');
        if (!resourcesModal) {
            resourcesModal = document.createElement('div');
            resourcesModal.id = 'resources-modal';
            resourcesModal.className = 'modal-overlay';
            document.body.appendChild(resourcesModal);
        }
        resourcesModal.innerHTML = buildResourcesModal();

        let solutionsModal = document.getElementById('solutions-modal');
        if (!solutionsModal) {
            solutionsModal = document.createElement('div');
            solutionsModal.id = 'solutions-modal';
            solutionsModal.className = 'modal-overlay';
            document.body.appendChild(solutionsModal);
        }
        solutionsModal.innerHTML = buildSolutionsModal();

        /* ── Event Listeners ──────────────────────────────── */
        function openModal(modal) {
            if (!modal) return;
            modal.classList.add('active');
            document.body.style.overflow = 'hidden';
        }

        function closeModal(modal) {
            if (!modal) return;
            modal.classList.remove('active');
            document.body.style.overflow = '';
        }

        function closeAllModals() {
            document.querySelectorAll('.modal-overlay').forEach(m => m.classList.remove('active'));
            document.body.style.overflow = '';
        }

        // Open Resources Hub on nav "Resources" clicks
        document.querySelectorAll('.nav-link[href*="docs.html"], .open-resources').forEach(btn => {
            btn.addEventListener('click', e => {
                e.preventDefault();
                openModal(resourcesModal);
            });
        });

        // Close buttons (delegated — works after injection)
        document.addEventListener('click', e => {
            if (e.target.closest('.modal-close')) {
                closeModal(e.target.closest('.modal-overlay'));
            }
            // Click outside
            if (e.target.classList.contains('modal-overlay')) {
                closeModal(e.target);
            }
            // Solutions Catalog trigger
            if (e.target.closest('[data-trigger="solutions"]')) {
                e.preventDefault();
                closeModal(resourcesModal);
                setTimeout(() => openModal(solutionsModal), 280);
            }
        });

        // Escape key
        document.addEventListener('keydown', e => {
            if (e.key === 'Escape') closeAllModals();
        });
    });
})();

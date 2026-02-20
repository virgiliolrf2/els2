// Elysium Swarm Visualization
class SwarmMap {
    constructor(canvasId) {
        this.canvas = document.getElementById(canvasId);
        this.ctx = this.canvas.getContext('2d');
        this.nodes = [];
        this.connections = [];
        this.centerX = this.canvas.width / 2;
        this.centerY = this.canvas.height / 2;

        // Resize handler
        window.addEventListener('resize', () => this.resize());
        this.resize();

        // Loop
        this.animate = this.animate.bind(this);
        requestAnimationFrame(this.animate);
    }

    resize() {
        this.canvas.width = this.canvas.parentElement.clientWidth;
        this.canvas.height = 300; // Fixed height
        this.centerX = this.canvas.width / 2;
        this.centerY = this.canvas.height / 2;
    }

    updateNodes(nodeData) {
        // nodeData should be array of {id, lat, long, status}
        // For now we simulate positions since we don't have real geo-coords yet

        this.nodes = nodeData.map((n, i) => {
            // Distribute in a circle for now if no coords
            const angle = (i / nodeData.length) * Math.PI * 2;
            const radius = 100 + Math.random() * 20;
            return {
                x: this.centerX + Math.cos(angle) * radius,
                y: this.centerY + Math.sin(angle) * radius,
                id: n.worker_id,
                status: (Date.now() / 1000 - n.last_seen) < 60 ? 'online' : 'offline',
                pulse: Math.random() * Math.PI
            };
        });

        // Create Master Node center
        this.nodes.push({
            x: this.centerX,
            y: this.centerY,
            id: 'MASTER',
            status: 'master',
            pulse: 0
        });
    }

    draw() {
        this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);

        // Draw connections
        this.ctx.lineWidth = 1;
        this.nodes.forEach(node => {
            if (node.id === 'MASTER') return;

            const master = this.nodes.find(n => n.id === 'MASTER');
            if (node.status === 'online') {
                this.ctx.beginPath();
                this.ctx.strokeStyle = `rgba(16, 185, 129, ${0.1 + Math.sin(Date.now() / 500 + node.pulse) * 0.1})`; // Beating emerald
                this.ctx.moveTo(node.x, node.y);
                this.ctx.lineTo(master.x, master.y);
                this.ctx.stroke();

                // Active packet
                const time = Date.now() / 1000;
                const progress = (time + node.pulse) % 2 / 2; // 0 to 1
                const packetX = node.x + (master.x - node.x) * progress;
                const packetY = node.y + (master.y - node.y) * progress;

                this.ctx.beginPath();
                this.ctx.fillStyle = '#10b981';
                this.ctx.arc(packetX, packetY, 2, 0, Math.PI * 2);
                this.ctx.fill();
            }
        });

        // Draw Nodes
        this.nodes.forEach(node => {
            this.ctx.beginPath();
            if (node.id === 'MASTER') {
                this.ctx.fillStyle = '#0f172a';
                this.ctx.arc(node.x, node.y, 8, 0, Math.PI * 2);
                this.ctx.fill();
                this.ctx.strokeStyle = '#10b981';
                this.ctx.lineWidth = 2;
                this.ctx.stroke();
            } else {
                this.ctx.fillStyle = node.status === 'online' ? '#10b981' : '#cbd5e1';
                this.ctx.arc(node.x, node.y, 4, 0, Math.PI * 2);
                this.ctx.fill();

                // Pulse effect
                if (node.status === 'online') {
                    this.ctx.beginPath();
                    this.ctx.strokeStyle = `rgba(16, 185, 129, ${0.5 + Math.sin(Date.now() / 200) * 0.5})`;
                    this.ctx.arc(node.x, node.y, 4 + Math.sin(Date.now() / 200) * 4, 0, Math.PI * 2);
                    this.ctx.stroke();
                }
            }
        });
    }

    animate() {
        this.draw();
        requestAnimationFrame(this.animate);
    }
}

// Init when loaded
window.SwarmMap = SwarmMap;

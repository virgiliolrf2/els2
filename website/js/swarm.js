/**
 * swarm.js
 * Visualizes the Elysium Network as a connected swarm of nodes.
 */

const canvas = document.getElementById('swarmCanvas');
const ctx = canvas ? canvas.getContext('2d') : null;

let nodes = [];
const CONNECTION_DISTANCE = 100;
const MOUSE_DISTANCE = 150;

class Node {
    constructor() {
        this.x = Math.random() * canvas.width;
        this.y = Math.random() * canvas.height;
        this.vx = (Math.random() - 0.5) * 0.5;
        this.vy = (Math.random() - 0.5) * 0.5;
        this.size = Math.random() * 2 + 1;
        this.color = '#10b981'; // Emerald-500
    }

    update() {
        this.x += this.vx;
        this.y += this.vy;

        // Bounce off walls
        if (this.x < 0 || this.x > canvas.width) this.vx *= -1;
        if (this.y < 0 || this.y > canvas.height) this.vy *= -1;
    }

    draw() {
        ctx.beginPath();
        ctx.arc(this.x, this.y, this.size, 0, Math.PI * 2);
        ctx.fillStyle = this.color;
        ctx.fill();

        // Glow effect
        ctx.shadowBlur = 10;
        ctx.shadowColor = this.color;
    }
}

if (canvas && ctx) {
    resizeCanvas();
    window.addEventListener('resize', resizeCanvas);
    initSwarm(50); // Start with 50 virtual nodes
    animate();
}

function resizeCanvas() {
    canvas.width = canvas.parentElement.clientWidth;
    canvas.height = canvas.parentElement.clientHeight;
}

function initSwarm(count) {
    nodes = [];
    for (let i = 0; i < count; i++) {
        nodes.push(new Node());
    }
}

function animate() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Draw connections first
    ctx.strokeStyle = 'rgba(16, 185, 129, 0.15)';
    ctx.lineWidth = 1;

    for (let i = 0; i < nodes.length; i++) {
        for (let j = i + 1; j < nodes.length; j++) {
            const dx = nodes[i].x - nodes[j].x;
            const dy = nodes[i].y - nodes[j].y;
            const dist = Math.sqrt(dx * dx + dy * dy);

            if (dist < CONNECTION_DISTANCE) {
                ctx.beginPath();
                ctx.moveTo(nodes[i].x, nodes[i].y);
                ctx.lineTo(nodes[j].x, nodes[j].y);
                ctx.stroke();
            }
        }
    }

    // Draw nodes
    nodes.forEach(node => {
        node.update();
        node.draw();
    });

    // Reset shadow for performance
    ctx.shadowBlur = 0;

    requestAnimationFrame(animate);
}

// Listen for stats updates to adjust node count
document.addEventListener('statsUpdated', (e) => {
    const realNodeCount = e.detail.nodes_online || 0;
    // Map real nodes to visual nodes (e.g. 1 real = 5 visual for impact, minimum 20)
    const visualCount = Math.max(20, Math.min(200, realNodeCount * 5));

    if (nodes.length !== visualCount) {
        // Smooth transition could be added here, currently just re-init
        // initSwarm(visualCount); 
    }

    // Update the counter text
    const counter = document.getElementById('swarm-nodes');
    if (counter) counter.innerText = realNodeCount;
});

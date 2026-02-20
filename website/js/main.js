/**
 * Elysium Website - Main JavaScript
 * Handles navigation, animations, and interactivity
 */

// DOM Ready
document.addEventListener('DOMContentLoaded', () => {
    initNavigation();
    initScrollAnimations();
    initSmoothScroll();
});

/**
 * Navigation - Mobile toggle & scroll effects
 */
function initNavigation() {
    const nav = document.getElementById('nav');
    const navToggle = document.getElementById('nav-toggle');
    const navLinks = document.getElementById('nav-links');

    // Mobile menu toggle
    if (navToggle && navLinks) {
        navToggle.addEventListener('click', () => {
            navLinks.classList.toggle('open');
            navToggle.classList.toggle('open');
        });
    }

    // Nav background on scroll
    let lastScroll = 0;
    window.addEventListener('scroll', () => {
        const currentScroll = window.scrollY;

        if (currentScroll > 50) {
            nav.classList.add('scrolled');
        } else {
            nav.classList.remove('scrolled');
        }

        // Hide/show on scroll direction
        if (currentScroll > lastScroll && currentScroll > 100) {
            nav.style.transform = 'translateY(-100%)';
        } else {
            nav.style.transform = 'translateY(0)';
        }

        lastScroll = currentScroll;
    });
}

/**
 * Scroll-triggered animations using Intersection Observer
 */
function initScrollAnimations() {
    const animatedElements = document.querySelectorAll(
        '.feature-card, .step, .testimonial-card, .section-header'
    );

    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry, index) => {
            if (entry.isIntersecting) {
                // Stagger animation delay
                entry.target.style.animationDelay = `${index * 0.1}s`;
                entry.target.classList.add('animate-fade-in-up');
                observer.unobserve(entry.target);
            }
        });
    }, {
        threshold: 0.1,
        rootMargin: '0px 0px -50px 0px'
    });

    animatedElements.forEach(el => {
        el.style.opacity = '0';
        observer.observe(el);
    });
}

/**
 * Smooth scroll for anchor links
 */
function initSmoothScroll() {
    document.querySelectorAll('a[href^="#"]').forEach(anchor => {
        anchor.addEventListener('click', function (e) {
            e.preventDefault();
            const href = this.getAttribute('href');
            if (href === '#' || !href.startsWith('#')) return;

            try {
                const target = document.querySelector(href);
                if (target) {
                    const navHeight = document.getElementById('nav').offsetHeight;
                    const targetPosition = target.getBoundingClientRect().top + window.scrollY - navHeight;

                    window.scrollTo({
                        top: targetPosition,
                        behavior: 'smooth'
                    });
                }
            } catch (err) {
                console.warn('Invalid selector:', href);
            }
        });
    });
}

/**
 * Pricing Calculator - Used on pricing page
 */
function initPricingCalculator() {
    const gpuSelect = document.getElementById('gpu-hours');
    const priceDisplay = document.getElementById('calculated-price');
    const ratePerHour = 0.75;

    if (gpuSelect && priceDisplay) {
        gpuSelect.addEventListener('input', () => {
            const hours = parseInt(gpuSelect.value);
            const price = (hours * ratePerHour).toFixed(2);
            priceDisplay.textContent = `$${price}`;
        });
    }
}

/**
 * Earnings Calculator - Used on download page
 */
function initEarningsCalculator() {
    const gpuSelect = document.getElementById('gpu');
    const hoursInput = document.getElementById('hours');
    const hoursValue = document.getElementById('hoursValue');
    const earningsDisplay = document.getElementById('earnings');

    function calculate() {
        if (gpuSelect && hoursInput && earningsDisplay) {
            const rate = parseFloat(gpuSelect.value);
            const hours = parseInt(hoursInput.value);
            const monthly = Math.round(rate * hours * 30);

            if (hoursValue) hoursValue.textContent = hours;
            earningsDisplay.textContent = monthly;
        }
    }

    if (gpuSelect) gpuSelect.addEventListener('change', calculate);
    if (hoursInput) hoursInput.addEventListener('input', calculate);
}

/**
 * Form validation
 */
function validateEmail(email) {
    const re = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    return re.test(email);
}

/**
 * Newsletter signup
 */
function handleNewsletterSignup(e) {
    e.preventDefault();
    const emailInput = e.target.querySelector('input[type="email"]');
    const email = emailInput.value;

    if (!validateEmail(email)) {
        showToast('Please enter a valid email address', 'error');
        return;
    }

    // TODO: Send to backend
    showToast('Thanks for subscribing!', 'success');
    emailInput.value = '';
}

/**
 * Toast notifications
 */
function showToast(message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = message;

    document.body.appendChild(toast);

    // Trigger animation
    requestAnimationFrame(() => {
        toast.classList.add('show');
    });

    // Remove after delay
    setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}

/**
 * Copy to clipboard
 */
function copyToClipboard(text) {
    navigator.clipboard.writeText(text).then(() => {
        showToast('Copied to clipboard!', 'success');
    }).catch(() => {
        showToast('Failed to copy', 'error');
    });
}

// Export for use in other pages
window.Elysium = {
    initPricingCalculator,
    initEarningsCalculator,
    showToast,
    copyToClipboard,
    getApiBase() {
        return (window.location.hostname === 'localhost' || window.location.protocol === 'file:')
            ? 'http://localhost:5000'
            : 'https://api.elysium.ai';
    }
};

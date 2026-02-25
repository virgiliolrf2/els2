#!/usr/bin/env python3
"""
Elysium AI — Decentralized AI Training SDK
Universal AI model training library for distributed compute.

Install:
    pip install elysium-ai

Usage:
    els train llm --model mistral-7b --dataset ./data.json
"""

from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as f:
    long_description = f.read()

setup(
    name="elysium-ai",
    version="0.1.0",
    author="Elysium Team",
    author_email="team@elysium-network.io",
    description="Decentralized AI model training — train any model across distributed GPU nodes",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/elysium-network/elysium",
    project_urls={
        "Bug Tracker": "https://github.com/elysium-network/elysium/issues",
        "Documentation": "https://docs.elysium.ai",
        "Source Code": "https://github.com/elysium-network/elysium",
    },
    packages=find_packages(),
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "Intended Audience :: Science/Research",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Scientific/Engineering :: Artificial Intelligence",
        "Topic :: System :: Distributed Computing",
    ],
    python_requires=">=3.9",
    install_requires=[
        "torch>=2.0.0",
        "transformers>=4.35.0",
        "datasets>=2.14.0",
        "accelerate>=0.25.0",
        "peft>=0.7.0",
        "trl>=0.7.0",
        "bitsandbytes>=0.41.0",
        "scipy",
    ],
    extras_require={
        "audio": [
            "librosa>=0.10.0",
            "soundfile>=0.12.0",
        ],
        "vision": [
            "pillow>=9.0.0",
        ],
        "dev": [
            "pytest>=7.0.0",
            "pytest-cov>=4.0.0",
            "black>=23.0.0",
            "flake8>=6.0.0",
        ],
        "all": [
            "librosa>=0.10.0",
            "soundfile>=0.12.0",
            "pillow>=9.0.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "els=els.__main__:main",
        ],
    },
    include_package_data=True,
    keywords=[
        "machine-learning",
        "deep-learning",
        "transformers",
        "llm",
        "fine-tuning",
        "lora",
        "peft",
        "nlp",
        "pytorch",
    ],
)

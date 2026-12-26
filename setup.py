from pathlib import Path

from setuptools import find_packages, setup

setup(
    name="multi-ai-agent",
    version="1.0.0",
    python_requires=">=3.12,<3.13",
    packages=find_packages(include=["app", "app.*"]),
    install_requires=Path("requirements.in").read_text(encoding="utf-8").splitlines(),
)

"""
ELS CLI Entry Point
This module provides the 'els' command when installed via pip.
"""

import sys

def main():
    """Main entry point for the 'els' command"""
    from els.cli import main as cli_main
    cli_main()

if __name__ == '__main__':
    main()

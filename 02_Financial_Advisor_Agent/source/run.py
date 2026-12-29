#!/usr/bin/env python
"""Project startup script"""

import os
import sys
# run.py or app.py - must be at the very beginning
from dotenv import load_dotenv
load_dotenv()  # Loads .env file from project root directory

# Add backend path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))

if __name__ == '__main__':
    from backend.app import app
    print("""
    ╔══════════════════════════════════════════════════════════════╗
    ║                                                              ║
    ║     🤖 AI Intelligent Investment Advisor Started             ║
    ║                                                              ║
    ║     Access URL: http://localhost:5000                       ║
    ║                                                              ║
    ║     Multi-Agent Team:                                       ║
    ║     😊 Sentiment Analyst → Interprets market sentiment & news║
    ║     📊 Technical Analyst → Calculates indicators & signals   ║
    ║     ⚠️  Risk Analyst → Assesses risk & position sizing       ║
    ║     🎯 Decision Analyst → Synthesizes investment recommendations║
    ║                                                              ║
    ╚══════════════════════════════════════════════════════════════╝
    """)
    app.run(debug=False, host='0.0.0.0', port=5000)
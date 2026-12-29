"""Simple configuration manager for the current project structure"""

import json
import os
from typing import Dict, Optional


class ConfigManager:
    """Simple configuration manager"""
    
    def __init__(self):
        self.backend_dir = os.path.dirname(os.path.abspath(__file__))
        self._hk_lot_sizes = None
        self._default_lot_size = 100
    
    @property
    def hk_lot_sizes(self) -> Dict[str, int]:
        """Lazy load HK lot sizes from JSON file"""
        if self._hk_lot_sizes is None:
            self._load_hk_lot_sizes()
        return self._hk_lot_sizes
    
    def _load_hk_lot_sizes(self):
        """Load HK lot sizes from JSON file"""
        config_file = os.path.join(self.backend_dir, 'hk_lot_sizes.json')
        
        if not os.path.exists(config_file):
            # Create default config if not exists
            self._hk_lot_sizes = {}
            self._save_default_config(config_file)
            return
        
        try:
            with open(config_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                self._default_lot_size = data.get('default_lot_size', 100)
                self._hk_lot_sizes = data.get('stocks', {})
        except Exception as e:
            print(f"[ConfigManager] Error loading HK lot sizes: {e}")
            self._hk_lot_sizes = {}
    
    def _save_default_config(self, config_file: str):
        """Save default configuration"""
        default_config = {
            "description": "Hong Kong stock lot sizes (shares per board lot)",
            "last_updated": "2024-01-15",
            "default_lot_size": 100,
            "stocks": {
                "00700": 100,
                "09988": 100,
                "03690": 100,
                "01810": 500,
                "01211": 500,
                "00388": 100,
                "02318": 1000
            }
        }
        try:
            with open(config_file, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=2, ensure_ascii=False)
            self._hk_lot_sizes = default_config['stocks']
            self._default_lot_size = default_config['default_lot_size']
        except Exception as e:
            print(f"[ConfigManager] Error saving default config: {e}")
    
    def get_hk_lot_size(self, symbol: str, default: int = None) -> int:
        """Get lot size for a specific HK stock"""
        # Remove market prefix if present
        clean_symbol = symbol.replace('HK.', '').replace('.HK', '')
        
        if default is None:
            default = self._default_lot_size
        
        return self.hk_lot_sizes.get(clean_symbol, default)


# Global instance
_config_manager = None

def get_config_manager() -> ConfigManager:
    """Get global config manager instance"""
    global _config_manager
    if _config_manager is None:
        _config_manager = ConfigManager()
    return _config_manager
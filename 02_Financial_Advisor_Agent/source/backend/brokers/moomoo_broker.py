import moomoo as mm
from typing import Dict, Optional, Tuple
import sys
import os

# Add parent directory to path for imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Import from backend
from backend.config_manager import get_config_manager


class MooMooBroker:
    def __init__(self, host='127.0.0.1', port=11111):
        self.host = host
        self.port = port
        self._trd_ctx = None
        self.config_manager = get_config_manager()

    def _get_hk_lot_size(self, symbol: str) -> int:
        """get lot size of hk stock（from hk_lot_sizes）"""
        return self.config_manager.get_hk_lot_size(symbol)
    
    def _adjust_hk_quantity(self, symbol: str, quantity: int) -> Tuple[int, int]:
        """
        adjust hk quantity
        return: (adjusted_quantity, lots)
        """
        lot_size = self._get_hk_lot_size(symbol)
        
        # Calculate the number of moves (at least 1 move)
        lots = max(1, quantity // lot_size)
        adjusted_qty = lots * lot_size
        
        if quantity != adjusted_qty:
            print(f"[MooMoo] HK stock: adjusted {quantity} -> {adjusted_qty} shares ({lots} lot(s) of {lot_size})")
        
        return adjusted_qty, lots
    
    def _get_trade_context(self):
        if self._trd_ctx is None:
            self._trd_ctx = mm.OpenSecTradeContext(
                host=self.host, 
                port=self.port
            )
        return self._trd_ctx
    
    def _convert_symbol(self, symbol: str) -> str:
        """transform to MooMoo format"""
        symbol = str(symbol).upper().strip()
        
        # already correct
        if symbol.startswith(('US.', 'HK.', 'JP.', 'SH.', 'SZ.')):
            return symbol
        
        # HK：5 digits
        if symbol.isdigit() and len(symbol) == 5:
            return f"HK.{symbol}"
        
        # JP：4 digits
        if symbol.isdigit() and len(symbol) == 4:
            return f"JP.{symbol}"
        
        # SH：6 digits
        if symbol.isdigit() and len(symbol) == 6:
            if symbol.startswith('6'):
                return f"SH.{symbol}"
            return f"SZ.{symbol}"
        
        # USA：
        if symbol.isalpha():
            return f"US.{symbol}"
        
        return symbol
    
    def place_order(self, symbol: str, action: str, quantity: int, price: float) -> Dict:
        try:
            # code transform
            converted_symbol = self._convert_symbol(symbol)

            # ========== Handling Hong Kong stocks in board lots ==========
            original_quantity = quantity
            if converted_symbol.startswith('HK.'):
                quantity, lots = self._adjust_hk_quantity(converted_symbol, quantity)
            # ==================================

            print(f"[MooMoo] Order: {action} {quantity} {converted_symbol} @ ${price}")
            
            trd_ctx = self._get_trade_context()
            trd_side = mm.TrdSide.BUY if action.lower() == 'buy' else mm.TrdSide.SELL
            
            ret, data = trd_ctx.place_order(
                price=price,
                qty=quantity,
                code=converted_symbol,
                trd_side=trd_side,
                trd_env=mm.TrdEnv.SIMULATE
            )
            
            if ret == mm.RET_OK:
                print(f"[MooMoo] ✅ Order successful")
                return {'success': True, 'order_id': data['order_id'].iloc[0] if not data.empty else None}
            else:
                print(f"[MooMoo] ❌ Order failed: {data}")
                return {'success': False, 'error': str(data)}
        except Exception as e:
            print(f"[MooMoo] Exception: {e}")
            return {'success': False, 'error': str(e)}
    
    def close(self):
        if self._trd_ctx:
            self._trd_ctx.close()

    # Order placement method based on position percentage
    def place_order_with_position_pct(self, 
                                      symbol: str, 
                                      action: str, 
                                      position_pct: float,
                                      current_price: float,
                                      portfolio_value: float,
                                      confidence: int = 50,
                                      reason: str = "") -> Dict:
        """Order placement method based on position percentage"""
        trade_value = portfolio_value * (position_pct / 100)
        quantity = int(trade_value / current_price)
        
        if quantity <= 0:
            return {
                'success': False, 
                'error': f'Insufficient funds: trade_value=${trade_value:.2f}, price=${current_price}'
            }
        
        print(f"[MooMoo] Position-based order: {position_pct}% of ${portfolio_value:,.0f} = ${trade_value:.2f} -> {quantity} shares")
        
        return self.place_order(symbol, action, quantity, current_price)
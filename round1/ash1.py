import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        self.product = 'ASH_COATED_OSMIUM'
        self.pos_limit = 80  # Adjust if Osmium's actual limit differs in the simulator
        
        # --- Rolling Window Parameters ---
        self.window = 100     # Window for calculating Z-scores
        self.span = 50         # Span for the EMA
        self.alpha = 2 / (self.span + 1)
        
        # --- Tuning Parameters (For Optimizer) ---
        self.k_margin =K_MARGIN_PLACEHOLDER   # Spread multiplier 
        self.risk_factor =RISK_FACTOR_PLACEHOLDER # Inventory emergency brake
        
        # --- Brain 1: Directional Coefficients (R^2 = 0.428) ---
        self.d_const = -0.5366
        self.d_obi_z = 0.9975
        self.d_ema_div_z = -0.8343
        self.d_ema_sq_signed = -0.3123
        
        # --- Brain 2: Volatility Coefficients (R^2 = 0.340) ---
        self.v_const = 0.9155
        self.v_abs_obi_z = 1.0276
        self.v_abs_ema_div_z = 1.3026

    def run(self, state: TradingState) -> tuple[Dict[str, List[Order]], int, str]:
        result = {}
        conversions = 0
        
        # 1. STATE MANAGEMENT
        trader_state = {"ema": None, "obi_hist": [], "div_hist": []}
        if state.traderData:
            try:
                trader_state = json.loads(state.traderData)
            except Exception:
                pass

        if self.product not in state.order_depths:
            return result, conversions, json.dumps(trader_state)

        order_depth: OrderDepth = state.order_depths[self.product]
        current_pos = state.position.get(self.product, 0)

        if len(order_depth.sell_orders) > 0 and len(order_depth.buy_orders) > 0:
            
            # 2. READ THE MARKET 
            best_ask = min(order_depth.sell_orders.keys())
            best_bid = max(order_depth.buy_orders.keys())
            mid_price = (best_ask + best_bid) / 2.0
            current_half_spread = (best_ask - best_bid) / 2.0

            # 3. STRICT LEVEL 1 OBI
            bid_vol_1 = order_depth.buy_orders[best_bid]
            ask_vol_1 = abs(order_depth.sell_orders[best_ask]) 

            if bid_vol_1 > 0 and ask_vol_1 > 0:
                obi_l1 = bid_vol_1 / (bid_vol_1 + ask_vol_1)
            elif bid_vol_1 > 0 and ask_vol_1 == 0:
                obi_l1 = 1.0  
            elif bid_vol_1 == 0 and ask_vol_1 > 0:
                obi_l1 = 0.0  
            else:
                obi_l1 = 0.5  

            # 4. EMA DIVERGENCE
            if trader_state["ema"] is None:
                trader_state["ema"] = mid_price
            
            trader_state["ema"] = (mid_price * self.alpha) + (trader_state["ema"] * (1 - self.alpha))
            current_div = mid_price - trader_state["ema"]

            # 5. ROLLING HISTORY
            trader_state["obi_hist"].append(obi_l1)
            trader_state["div_hist"].append(current_div)

            if len(trader_state["obi_hist"]) > self.window:
                trader_state["obi_hist"].pop(0)
                trader_state["div_hist"].pop(0)

            # 6. FEATURE ENGINEERING (Z-Scores)
            expected_fair_price = mid_price
            dynamic_margin = current_half_spread  # Default to market spread during warmup
            pred_bps = 0.0

            # Wait for at least 15 ticks to compute reliable statistics
            if len(trader_state["obi_hist"]) >= min(15, self.window):
                
                # Numpy calculations (ddof=1 matches Pandas std exactly)
                obi_mean = np.mean(trader_state["obi_hist"])
                obi_std = np.std(trader_state["obi_hist"], ddof=1) + 1e-8
                
                div_mean = np.mean(trader_state["div_hist"])
                div_std = np.std(trader_state["div_hist"], ddof=1) + 1e-8

                # Standardize live variables
                obi_z = (obi_l1 - obi_mean) / obi_std
                div_z = (current_div - div_mean) / div_std
                
                # Non-linear transformations
                div_sq_signed = np.sign(div_z) * (div_z ** 2)
                abs_obi_z = abs(obi_z)
                abs_div_z = abs(div_z)

                # --- 7. BRAIN 1: DIRECTIONAL ENGINE ---
                pred_bps = (self.d_const + 
                            (self.d_obi_z * obi_z) + 
                            (self.d_ema_div_z * div_z) + 
                            (self.d_ema_sq_signed * div_sq_signed))
                
                expected_fair_price = mid_price * (1 + (pred_bps / 10000.0))

                # # --- 8. BRAIN 2: VOLATILITY SHIELD ---
                # predicted_vol_bps = (self.v_const + 
                #                      (self.v_abs_obi_z * abs_obi_z) + 
                #                      (self.v_abs_ema_div_z * abs_div_z))
                
                # # Scale the spread margin based on predicted chaos and optimizer k-factor
                # dynamic_margin = mid_price * (predicted_vol_bps / 10000.0) * self.k_margin

                # --- 8. BRAIN 2: VOLATILITY SHIELD ---
                predicted_vol_bps = (self.v_const + 
                                     (self.v_abs_obi_z * abs_obi_z) + 
                                     (self.v_abs_ema_div_z * abs_div_z))
                
                # Raw margin from the regression
                raw_margin = mid_price * (predicted_vol_bps / 10000.0) * self.k_margin

                # --- 8.5 THE SAFETY CLAMPS ---
                # Rule 1: Never quote tighter than the current market's half-spread
                # Rule 2: Never widen your margin beyond 4 ticks (keep the noise bots hitting you)
                MAX_MARGIN = 4.0 
                dynamic_margin = max(current_half_spread, min(raw_margin, MAX_MARGIN))

            # 9. SMART "AGREEMENT" INVENTORY SKEW
            skew = 0.0
            # Only apply the penalty if our inventory direction fights the predicted price direction
            if current_pos > 0 and pred_bps < 0:
                skew = current_pos * self.risk_factor
            elif current_pos < 0 and pred_bps > 0:
                skew = current_pos * self.risk_factor

            # 10. FINAL PRICE GENERATION
            our_bid_price = int(round(expected_fair_price - dynamic_margin - skew))
            our_ask_price = int(round(expected_fair_price + dynamic_margin - skew))

            # 11. EXECUTION SIZING
            orders: List[Order] = []
            max_buy_qty = self.pos_limit - current_pos
            max_sell_qty = -self.pos_limit - current_pos

            if max_buy_qty > 0:
                orders.append(Order(self.product, our_bid_price, max_buy_qty))
            
            if max_sell_qty < 0:
                orders.append(Order(self.product, our_ask_price, max_sell_qty))

            result[self.product] = orders

        # Pack state for next tick
        new_trader_data = json.dumps(trader_state)
        return result, conversions, new_trader_data
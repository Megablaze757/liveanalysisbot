import asyncio
import json
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, time as dt_time
import time
import os
import sys
import requests
import yfinance as yf
from typing import Dict, List, Optional, Tuple, Any, Union
from dataclasses import dataclass
from collections import deque, defaultdict
import warnings
import pytz
warnings.filterwarnings('ignore')

# =============================================
# GLOBAL CONFIGURATION - DUAL STRATEGY
# =============================================
TELEGRAM_BOT_TOKEN = "8535394169:AAE-GUriAU8THtypY2p82ewEgXqMC4twLas"
TELEGRAM_CHAT_ID = "-1003525746518"
SEND_TO_TELEGRAM = True

# Trading hours: London/NY overlap (8:00-21:00 GMT)
STRATEGY_TIMEZONE = pytz.timezone('Europe/London')
DAILY_REPORT_TIME = dt_time(17, 0)  # 17:00 GMT

# =============================================
# STRATEGY 1: MY EXACT GOLD STRATEGY PARAMETERS
# =============================================
GOLD_STRATEGY_PARAMS = {
    'MIN_RR': 2.0,  # Minimum 1:2 Risk/Reward
    'TARGET_RR': 2.5,  # Target 1:2.5
    'MAX_RR': 4.0,  # Maximum 1:4
    'MIN_CONFIDENCE': 65,  # Minimum 65% probability
    'OPTIMAL_CONFIDENCE': 75,  # Target 75%+ probability
    'MAX_TRADES_PER_DAY': 2,  # Maximum 2 trades per day
    'MIN_SWING_DISTANCE': 20,  # 20 point minimum swing
    'STOP_BUFFER': 15,  # 15 point buffer beyond key level
    'PARTIAL_CLOSE_TP1': 0.3,  # Close 30% at 1:1 RRR
    'PARTIAL_CLOSE_TP2': 0.4,  # Close 40% at 1:2 RRR
    'LET_RUN_TP3': 0.3,  # Let 30% run for 1:3+ RRR
    'SCAN_INTERVAL_MINUTES': 30,  # Scan every 30 minutes
    'TIMEFRAMES': ['1D', '4H', '1H']  # No lower than 1H
}

# =============================================
# STRATEGY 2: BTC FAST STRATEGY PARAMETERS
# =============================================
BTC_FAST_STRATEGY_PARAMS = {
    'MIN_RR': 1.5,  # Lower R:R for faster trades
    'MAX_TRADES_PER_DAY': 20,  # Many trades allowed
    'MIN_CONFIDENCE': 60,  # Lower confidence threshold
    'TIME_WINDOW_MINUTES': 15,  # Trade window
    'USE_TIMEFRAMES': ['15M', '5M', '1M'],  # Faster timeframes
    'PROFIT_TARGET_PCT': 0.3,  # 0.3% profit target
    'MAX_LOSS_PCT': 0.15,  # 0.15% stop loss
    'SCAN_INTERVAL_SECONDS': 60,  # Scan every minute
    'MIN_TRADE_DISTANCE': 0.5,  # 0.5% minimum distance
}

# =============================================
# HELPER FUNCTIONS
# =============================================

def get_strategy_time() -> datetime:
    """Get current time in strategy timezone."""
    return datetime.now(STRATEGY_TIMEZONE)

def is_trading_hours() -> bool:
    """Check if it's trading hours (8:00-21:00 GMT)."""
    now = get_strategy_time()
    hour = now.hour
    return 8 <= hour < 21

def format_price(price: float, instrument: str = 'XAUUSD') -> str:
    """Format price for display."""
    if instrument == 'XAUUSD':
        return f"{price:,.2f}"
    else:
        return f"{price:,.2f}"

# =============================================
# STRATEGY 1: MY EXACT GOLD STRATEGY
# =============================================

class GoldCriticalLevelStrategy:
    """My exact Gold trading strategy."""
    
    def __init__(self):
        self.analyzed_levels = {}
        self.last_analysis_time = {}
        self.consecutive_no_trades = 0
        
    def identify_critical_levels(self, df: pd.DataFrame, timeframe: str) -> Dict:
        """Identify critical support/resistance levels."""
        levels = {
            'support': [],
            'resistance': [],
            'key_levels': [],
            'market_structure': None,
            'trend': None,
            'current_price': float(df['close'].iloc[-1]) if not df.empty else None
        }
        
        if df is None or len(df) < 30:
            return levels
        
        # 1. SWING POINTS (Most Important)
        swing_lookback = 10 if timeframe in ['1D', '4H'] else 15
        
        for i in range(swing_lookback, len(df) - swing_lookback):
            # Swing Highs (Resistance)
            if df['high'].iloc[i] == df['high'].iloc[i-swing_lookback:i+swing_lookback+1].max():
                levels['resistance'].append({
                    'price': float(df['high'].iloc[i]),
                    'strength': 4,
                    'touches': self._count_touches(df, float(df['high'].iloc[i]), 'high'),
                    'timeframe': timeframe,
                    'type': 'swing_high',
                    'age': len(df) - i
                })
            
            # Swing Lows (Support)
            if df['low'].iloc[i] == df['low'].iloc[i-swing_lookback:i+swing_lookback+1].min():
                levels['support'].append({
                    'price': float(df['low'].iloc[i]),
                    'strength': 4,
                    'touches': self._count_touches(df, float(df['low'].iloc[i]), 'low'),
                    'timeframe': timeframe,
                    'type': 'swing_low',
                    'age': len(df) - i
                })
        
        # 2. PSYCHOLOGICAL LEVELS ($100 increments)
        current_price = float(df['close'].iloc[-1])
        base_level = round(current_price / 100) * 100
        
        for offset in [-200, -100, 0, 100, 200]:
            level = base_level + offset
            if level > 0:
                levels['key_levels'].append({
                    'price': level,
                    'strength': 2,
                    'touches': 0,
                    'timeframe': 'psychological',
                    'type': 'psychological',
                    'age': 0
                })
        
        levels['market_structure'] = self._identify_market_structure(df)
        levels['trend'] = self._identify_trend(df)
        
        return levels
    
    def _count_touches(self, df: pd.DataFrame, level: float, price_type: str) -> int:
        """Count how many times price has touched a level."""
        touches = 0
        tolerance = level * 0.001
        
        if price_type == 'high':
            for i in range(len(df)):
                if abs(df['high'].iloc[i] - level) <= tolerance:
                    touches += 1
        else:
            for i in range(len(df)):
                if abs(df['low'].iloc[i] - level) <= tolerance:
                    touches += 1
        
        return touches
    
    def _identify_market_structure(self, df: pd.DataFrame) -> str:
        """Identify market structure."""
        if len(df) < 20:
            return "INSUFFICIENT_DATA"
        
        highs = []
        lows = []
        
        for i in range(max(5, len(df)-20), len(df)-5):
            if (df['high'].iloc[i] > df['high'].iloc[i-5:i].max() and 
                df['high'].iloc[i] > df['high'].iloc[i+1:i+6].max()):
                highs.append(df['high'].iloc[i])
            
            if (df['low'].iloc[i] < df['low'].iloc[i-5:i].min() and 
                df['low'].iloc[i] < df['low'].iloc[i+1:i+6].min()):
                lows.append(df['low'].iloc[i])
        
        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1] > highs[-2] and lows[-1] > lows[-2]:
                return "UPTREND"
            elif highs[-1] < highs[-2] and lows[-1] < lows[-2]:
                return "DOWNTREND"
        
        return "RANGE"
    
    def _identify_trend(self, df: pd.DataFrame) -> str:
        """Identify trend using MA20."""
        if len(df) < 30:
            return "NEUTRAL"
        
        ma20 = df['close'].rolling(window=20).mean().iloc[-1]
        current_price = df['close'].iloc[-1]
        ma20_slope = self._calculate_slope(df['close'].rolling(window=20).mean())
        
        if current_price > ma20 and ma20_slope > 0:
            return "STRONG_BULLISH"
        elif current_price > ma20:
            return "BULLISH"
        elif current_price < ma20 and ma20_slope < 0:
            return "STRONG_BEARISH"
        elif current_price < ma20:
            return "BEARISH"
        else:
            return "NEUTRAL"
    
    def _calculate_slope(self, series: pd.Series) -> float:
        """Calculate slope of a series."""
        if len(series) < 5:
            return 0
        
        x = np.arange(len(series[-5:]))
        y = series[-5:].values
        slope, _ = np.polyfit(x, y, 1)
        return slope
    
    def analyze_for_setup(self, current_price: float, levels: Dict) -> Optional[Dict]:
        """Analyze for trade setup."""
        nearest_support = self._find_nearest_level(current_price, levels['support'])
        nearest_resistance = self._find_nearest_level(current_price, levels['resistance'])
        
        setup = None
        
        if nearest_support and abs(nearest_support['price'] - current_price) / current_price <= 0.003:
            setup = self._create_buy_setup(current_price, nearest_support, levels)
        
        if nearest_resistance and abs(nearest_resistance['price'] - current_price) / current_price <= 0.003:
            sell_setup = self._create_sell_setup(current_price, nearest_resistance, levels)
            if sell_setup and (not setup or sell_setup['probability'] > setup['probability']):
                setup = sell_setup
        
        return setup
    
    def _find_nearest_level(self, price: float, levels: List[Dict]) -> Optional[Dict]:
        """Find nearest level within reasonable distance."""
        if not levels:
            return None
        
        strong_levels = [l for l in levels if l['strength'] >= 3]
        if not strong_levels:
            return None
        
        nearest = min(strong_levels, key=lambda x: abs(x['price'] - price))
        
        if abs(nearest['price'] - price) / price <= 0.015:
            return nearest
        
        return None
    
    def _create_buy_setup(self, current_price: float, support: Dict, levels: Dict) -> Optional[Dict]:
        """Create BUY setup."""
        optimal_entry = support['price']
        
        lower_supports = [s for s in levels['support'] if s['price'] < support['price']]
        if lower_supports:
            next_support = max(lower_supports, key=lambda x: x['price'])
            stop_loss = next_support['price'] - GOLD_STRATEGY_PARAMS['STOP_BUFFER']
        else:
            stop_loss = support['price'] * 0.995
        
        min_stop = support['price'] - 20
        stop_loss = min(stop_loss, min_stop)
        
        risk = optimal_entry - stop_loss
        take_profit_1 = optimal_entry + risk * 1.0
        take_profit_2 = optimal_entry + risk * 2.0
        take_profit_3 = optimal_entry + risk * 3.0
        
        probability = self._calculate_setup_probability(
            direction='BUY',
            level=support,
            trend=levels['trend'],
            structure=levels['market_structure'],
            risk=risk,
            reward=take_profit_2 - optimal_entry
        )
        
        if probability < GOLD_STRATEGY_PARAMS['MIN_CONFIDENCE']:
            return None
        
        if self.consecutive_no_trades < 2:
            return None
        
        return {
            'symbol': 'XAUUSD',
            'direction': 'BUY',
            'entry_zone': {
                'lower': optimal_entry * 0.999,
                'upper': optimal_entry * 1.001,
                'optimal': optimal_entry
            },
            'stop_loss': stop_loss,
            'take_profit_1': take_profit_1,
            'take_profit_2': take_profit_2,
            'take_profit_3': take_profit_3,
            'risk': risk,
            'reward_2': take_profit_2 - optimal_entry,
            'risk_reward_2': (take_profit_2 - optimal_entry) / risk if risk > 0 else 0,
            'probability': probability,
            'confidence': 'HIGH' if probability >= 75 else 'MEDIUM',
            'setup_type': 'SUPPORT_BOUNCE',
            'trend': levels['trend'],
            'structure': levels['market_structure'],
            'timestamp': get_strategy_time(),
            'current_price': current_price,
            'level_strength': support['strength'],
            'strategy_type': 'GOLD'
        }
    
    def _create_sell_setup(self, current_price: float, resistance: Dict, levels: Dict) -> Optional[Dict]:
        """Create SELL setup."""
        optimal_entry = resistance['price']
        
        higher_resistances = [r for r in levels['resistance'] if r['price'] > resistance['price']]
        if higher_resistances:
            next_resistance = min(higher_resistances, key=lambda x: x['price'])
            stop_loss = next_resistance['price'] + GOLD_STRATEGY_PARAMS['STOP_BUFFER']
        else:
            stop_loss = resistance['price'] * 1.005
        
        min_stop = resistance['price'] + 20
        stop_loss = max(stop_loss, min_stop)
        
        risk = stop_loss - optimal_entry
        take_profit_1 = optimal_entry - risk * 1.0
        take_profit_2 = optimal_entry - risk * 2.0
        take_profit_3 = optimal_entry - risk * 3.0
        
        probability = self._calculate_setup_probability(
            direction='SELL',
            level=resistance,
            trend=levels['trend'],
            structure=levels['market_structure'],
            risk=risk,
            reward=optimal_entry - take_profit_2
        )
        
        if probability < GOLD_STRATEGY_PARAMS['MIN_CONFIDENCE']:
            return None
        
        if self.consecutive_no_trades < 2:
            return None
        
        return {
            'symbol': 'XAUUSD',
            'direction': 'SELL',
            'entry_zone': {
                'lower': optimal_entry * 0.999,
                'upper': optimal_entry * 1.001,
                'optimal': optimal_entry
            },
            'stop_loss': stop_loss,
            'take_profit_1': take_profit_1,
            'take_profit_2': take_profit_2,
            'take_profit_3': take_profit_3,
            'risk': risk,
            'reward_2': optimal_entry - take_profit_2,
            'risk_reward_2': (optimal_entry - take_profit_2) / risk if risk > 0 else 0,
            'probability': probability,
            'confidence': 'HIGH' if probability >= 75 else 'MEDIUM',
            'setup_type': 'RESISTANCE_REJECTION',
            'trend': levels['trend'],
            'structure': levels['market_structure'],
            'timestamp': get_strategy_time(),
            'current_price': current_price,
            'level_strength': resistance['strength'],
            'strategy_type': 'GOLD'
        }
    
    def _calculate_setup_probability(self, direction: str, level: Dict, trend: str, 
                                   structure: str, risk: float, reward: float) -> float:
        """Calculate trade probability."""
        if risk <= 0:
            return 0
        
        base_prob = 50.0
        
        if level['strength'] >= 4:
            base_prob += 15
        elif level['strength'] == 3:
            base_prob += 10
        elif level['strength'] == 2:
            base_prob += 5
        else:
            base_prob -= 10
        
        if (direction == 'BUY' and trend in ['BULLISH', 'STRONG_BULLISH']) or \
           (direction == 'SELL' and trend in ['BEARISH', 'STRONG_BEARISH']):
            base_prob += 10
        elif trend == 'NEUTRAL':
            base_prob += 5
        else:
            base_prob -= 10
        
        if structure == 'UPTREND' and direction == 'BUY':
            base_prob += 5
        elif structure == 'DOWNTREND' and direction == 'SELL':
            base_prob += 5
        elif structure == 'RANGE':
            base_prob += 2
        else:
            base_prob -= 5
        
        rr_ratio = reward / risk
        if rr_ratio >= 3.0:
            base_prob += 10
        elif rr_ratio >= 2.0:
            base_prob += 5
        elif rr_ratio >= 1.5:
            base_prob += 0
        else:
            base_prob -= 15
        
        if is_trading_hours():
            base_prob += 5
        
        return max(40.0, min(85.0, base_prob))
    
    def should_take_trade(self, setup: Dict) -> bool:
        """Final check before taking trade."""
        if setup['risk_reward_2'] < GOLD_STRATEGY_PARAMS['MIN_RR']:
            return False
        
        if setup['probability'] < GOLD_STRATEGY_PARAMS['MIN_CONFIDENCE']:
            return False
        
        if not is_trading_hours():
            return False
        
        if setup['risk'] < 15:
            return False
        
        if self.consecutive_no_trades < 1:
            return False
        
        return True

# =============================================
# STRATEGY 2: BTC FAST STRATEGY
# =============================================

class BTCFastStrategy:
    """BTC Fast trading strategy."""
    
    def __init__(self):
        self.last_scan_time = {}
        self.consecutive_no_trades = 0
        
    def identify_levels(self, df: pd.DataFrame, timeframe: str) -> Dict:
        """Identify levels for BTC."""
        levels = {
            'support': [],
            'resistance': [],
            'trend': None,
            'current_price': float(df['close'].iloc[-1]) if not df.empty else None
        }
        
        if df is None or len(df) < 20:
            return levels
        
        # Simple pivot points for fast trading
        lookback = 5 if timeframe in ['15M', '5M'] else 10
        
        for i in range(lookback, len(df) - lookback):
            if df['high'].iloc[i] == df['high'].iloc[i-lookback:i+lookback+1].max():
                levels['resistance'].append({
                    'price': float(df['high'].iloc[i]),
                    'strength': 3,
                    'timeframe': timeframe,
                    'type': 'pivot_high'
                })
            
            if df['low'].iloc[i] == df['low'].iloc[i-lookback:i+lookback+1].min():
                levels['support'].append({
                    'price': float(df['low'].iloc[i]),
                    'strength': 3,
                    'timeframe': timeframe,
                    'type': 'pivot_low'
                })
        
        # Simple trend detection
        if len(df) >= 10:
            ma10 = df['close'].rolling(window=10).mean().iloc[-1]
            current_price = df['close'].iloc[-1]
            levels['trend'] = 'BULLISH' if current_price > ma10 else 'BEARISH'
        
        return levels
    
    def analyze_for_setup(self, current_price: float, levels: Dict, timeframe: str) -> Optional[Dict]:
        """Analyze for BTC setup."""
        if not levels['support'] or not levels['resistance']:
            return None
        
        nearest_support = min(levels['support'], key=lambda x: abs(x['price'] - current_price))
        nearest_resistance = min(levels['resistance'], key=lambda x: abs(x['price'] - current_price))
        
        dist_to_support = abs(nearest_support['price'] - current_price) / current_price
        dist_to_resistance = abs(nearest_resistance['price'] - current_price) / current_price
        
        # Quick decision based on proximity
        if dist_to_support < dist_to_resistance and dist_to_support <= 0.002:
            return self._create_btc_buy_setup(current_price, nearest_support, levels)
        elif dist_to_resistance <= 0.002:
            return self._create_btc_sell_setup(current_price, nearest_resistance, levels)
        
        return None
    
    def _create_btc_buy_setup(self, current_price: float, support: Dict, levels: Dict) -> Optional[Dict]:
        """Create BTC BUY setup."""
        optimal_entry = support['price']
        stop_loss = optimal_entry * (1 - BTC_FAST_STRATEGY_PARAMS['MAX_LOSS_PCT'] / 100)
        take_profit = optimal_entry * (1 + BTC_FAST_STRATEGY_PARAMS['PROFIT_TARGET_PCT'] / 100)
        
        risk = optimal_entry - stop_loss
        reward = take_profit - optimal_entry
        
        if reward / risk < BTC_FAST_STRATEGY_PARAMS['MIN_RR']:
            return None
        
        probability = 60 + (support['strength'] * 5)
        
        return {
            'symbol': 'BTCUSD',
            'direction': 'BUY',
            'entry_zone': {
                'lower': optimal_entry * 0.999,
                'upper': optimal_entry * 1.001,
                'optimal': optimal_entry
            },
            'stop_loss': stop_loss,
            'take_profit': take_profit,
            'risk': risk,
            'reward': reward,
            'risk_reward': reward / risk if risk > 0 else 0,
            'probability': probability,
            'confidence': 'MEDIUM',
            'setup_type': 'FAST_SUPPORT',
            'trend': levels['trend'],
            'timestamp': get_strategy_time(),
            'current_price': current_price,
            'strategy_type': 'BTC_FAST'
        }
    
    def _create_btc_sell_setup(self, current_price: float, resistance: Dict, levels: Dict) -> Optional[Dict]:
        """Create BTC SELL setup."""
        optimal_entry = resistance['price']
        stop_loss = optimal_entry * (1 + BTC_FAST_STRATEGY_PARAMS['MAX_LOSS_PCT'] / 100)
        take_profit = optimal_entry * (1 - BTC_FAST_STRATEGY_PARAMS['PROFIT_TARGET_PCT'] / 100)
        
        risk = stop_loss - optimal_entry
        reward = optimal_entry - take_profit
        
        if reward / risk < BTC_FAST_STRATEGY_PARAMS['MIN_RR']:
            return None
        
        probability = 60 + (resistance['strength'] * 5)
        
        return {
            'symbol': 'BTCUSD',
            'direction': 'SELL',
            'entry_zone': {
                'lower': optimal_entry * 0.999,
                'upper': optimal_entry * 1.001,
                'optimal': optimal_entry
            },
            'stop_loss': stop_loss,
            'take_profit': take_profit,
            'risk': risk,
            'reward': reward,
            'risk_reward': reward / risk if risk > 0 else 0,
            'probability': probability,
            'confidence': 'MEDIUM',
            'setup_type': 'FAST_RESISTANCE',
            'trend': levels['trend'],
            'timestamp': get_strategy_time(),
            'current_price': current_price,
            'strategy_type': 'BTC_FAST'
        }
    
    def should_take_trade(self, setup: Dict) -> bool:
        """Check if BTC trade should be taken."""
        if setup['risk_reward'] < BTC_FAST_STRATEGY_PARAMS['MIN_RR']:
            return False
        
        if setup['probability'] < BTC_FAST_STRATEGY_PARAMS['MIN_CONFIDENCE']:
            return False
        
        if self.consecutive_no_trades < 1:
            return False
        
        return True

# =============================================
# DATA FETCHER (DUAL STRATEGY)
# =============================================

class DataFetcher:
    """Fetches market data for both Gold and BTC."""
    
    def __init__(self):
        self.cache = {}
        self.cache_timeout = {
            '1D': 3600,
            '4H': 900,
            '1H': 300,
            '15M': 60,
            '5M': 30,
            '1M': 10
        }
    
    def fetch_data(self, symbol: str, timeframe: str) -> Optional[pd.DataFrame]:
        """Fetch OHLC data."""
        cache_key = f"{symbol}_{timeframe}"
        
        if cache_key in self.cache:
            cached_time, cached_data = self.cache[cache_key]
            if (get_strategy_time() - cached_time).seconds < self.cache_timeout.get(timeframe, 300):
                return cached_data
        
        try:
            ticker_map = {
                'XAUUSD': 'GC=F',
                'BTCUSD': 'BTC-USD',
            }
            
            yf_symbol = ticker_map.get(symbol, symbol)
            
            tf_map = {
                '1D': ('3mo', '1d'),
                '4H': ('1mo', '1h'),
                '1H': ('1mo', '1h'),
                '15M': ('5d', '15m'),
                '5M': ('2d', '5m'),
                '1M': ('1d', '1m'),
            }
            
            if timeframe in tf_map:
                period, interval = tf_map[timeframe]
            else:
                period, interval = '1mo', '1d'
            
            df = yf.download(yf_symbol, period=period, interval=interval, progress=False, ignore_tz=True)
            
            if isinstance(df, tuple) or df.empty or len(df) < 10:
                return None
            
            if isinstance(df, pd.DataFrame):
                df = df[['Open', 'High', 'Low', 'Close', 'Volume']]
                df.columns = ['open', 'high', 'low', 'close', 'volume']
            else:
                return None
            
            self.cache[cache_key] = (get_strategy_time(), df)
            return df
            
        except Exception as e:
            print(f"⚠️ Data fetch error for {symbol} {timeframe}: {str(e)[:50]}")
            return None
    
    def get_current_price(self, symbol: str) -> Optional[float]:
        """Get current price."""
        try:
            if symbol == 'XAUUSD':
                try:
                    response = requests.get("https://api.gold-api.com/price/XAU", timeout=5)
                    if response.status_code == 200:
                        return float(response.json()['price'])
                except:
                    df = self.fetch_data(symbol, '1H')
                    if df is not None and not df.empty:
                        return float(df['close'].iloc[-1])
            else:
                df = self.fetch_data(symbol, '1M')
                if df is not None and not df.empty:
                    return float(df['close'].iloc[-1])
            return None
        except Exception as e:
            print(f"⚠️ Price fetch error for {symbol}: {str(e)[:50]}")
            return None

# =============================================
# TRADE MANAGER (DUAL STRATEGY)
# =============================================

class TradeManager:
    """Manages trades for both strategies."""
    
    def __init__(self):
        self.active_trades = {}
        self.completed_trades = []
        self.daily_stats = {
            'XAUUSD': {'trades': 0, 'won': 0, 'lost': 0, 'pips': 0.0, 'max_trades': GOLD_STRATEGY_PARAMS['MAX_TRADES_PER_DAY']},
            'BTCUSD': {'trades': 0, 'won': 0, 'lost': 0, 'pips': 0.0, 'max_trades': BTC_FAST_STRATEGY_PARAMS['MAX_TRADES_PER_DAY']}
        }
        self.last_trade_time = {}
        self.active_symbols = set()
    
    def can_take_new_trade(self, symbol: str, strategy_type: str) -> bool:
        """Check if we can take a new trade."""
        if symbol in self.active_symbols:
            print(f"⚠️ Active trade exists for {symbol}")
            return False
        
        if symbol in self.last_trade_time and self.last_trade_time[symbol]:
            time_since_last = (get_strategy_time() - self.last_trade_time[symbol]).seconds / 60
            
            if strategy_type == 'BTC_FAST':
                min_time = 1
            else:
                min_time = 5
            
            if time_since_last < min_time:
                print(f"⚠️ Too soon for new {symbol} trade: {time_since_last:.1f} min")
                return False
        
        max_trades = self.daily_stats[symbol]['max_trades']
        if self.daily_stats[symbol]['trades'] >= max_trades:
            print(f"⚠️ Daily limit reached for {symbol}: {max_trades} trades")
            return False
        
        if symbol == 'XAUUSD' and not is_trading_hours():
            print(f"⚠️ Outside trading hours for Gold")
            return False
        
        return True
    
    def open_trade(self, setup: Dict) -> Optional[str]:
        """Open a new trade."""
        symbol = setup['symbol']
        strategy_type = setup['strategy_type']
        
        if not self.can_take_new_trade(symbol, strategy_type):
            return None
        
        trade_id = f"{symbol}_{setup['direction']}_{get_strategy_time().strftime('%H%M%S')}"
        
        trade = {
            'id': trade_id,
            'setup': setup,
            'status': 'ACTIVE',
            'opened_at': get_strategy_time(),
            'entries': [{'price': setup['entry_zone']['optimal'], 'size': 1.0}],
            'exits': [],
            'current_sl': setup['stop_loss'],
            'breakeven_triggered': False
        }
        
        if strategy_type == 'GOLD':
            trade['take_profit_1'] = setup['take_profit_1']
            trade['take_profit_2'] = setup['take_profit_2']
            trade['take_profit_3'] = setup['take_profit_3']
            trade['tp1_hit'] = False
            trade['tp2_hit'] = False
            trade['tp3_hit'] = False
        else:
            trade['take_profit'] = setup['take_profit']
            trade['tp_hit'] = False
        
        self.active_trades[trade_id] = trade
        self.daily_stats[symbol]['trades'] += 1
        self.last_trade_time[symbol] = get_strategy_time()
        self.active_symbols.add(symbol)
        
        print(f"✅ Trade opened: {trade_id}")
        return trade_id
    
    def check_trade_management(self, current_prices: Dict[str, float]) -> List[Dict]:
        """Check and manage active trades."""
        updates = []
        
        for trade_id, trade in list(self.active_trades.items()):
            symbol = trade['setup']['symbol']
            
            if symbol not in current_prices:
                continue
            
            current_price = current_prices[symbol]
            setup = trade['setup']
            
            if setup['strategy_type'] == 'GOLD':
                updates.extend(self._manage_gold_trade(trade_id, trade, current_price))
            else:
                updates.extend(self._manage_btc_trade(trade_id, trade, current_price))
        
        for update in updates:
            if update['action'] in ['TP3_HIT', 'SL_HIT', 'TP_HIT']:
                symbol = update['trade_id'].split('_')[0]
                if symbol in self.active_symbols:
                    self.active_symbols.remove(symbol)
        
        return updates
    
    def _manage_gold_trade(self, trade_id: str, trade: Dict, current_price: float) -> List[Dict]:
        """Manage Gold trade."""
        updates = []
        setup = trade['setup']
        
        # Check TP1
        if not trade['tp1_hit']:
            if (setup['direction'] == 'BUY' and current_price >= trade['take_profit_1']) or \
               (setup['direction'] == 'SELL' and current_price <= trade['take_profit_1']):
                
                trade['exits'].append({
                    'price': trade['take_profit_1'],
                    'size': GOLD_STRATEGY_PARAMS['PARTIAL_CLOSE_TP1'],
                    'reason': 'TP1'
                })
                
                trade['tp1_hit'] = True
                trade['breakeven_triggered'] = True
                trade['current_sl'] = trade['entries'][0]['price']
                
                updates.append({
                    'trade_id': trade_id,
                    'action': 'TP1_HIT',
                    'price': trade['take_profit_1'],
                    'message': f"30% closed at TP1 (1:1 RRR)"
                })
        
        # Check TP2
        elif not trade['tp2_hit']:
            if (setup['direction'] == 'BUY' and current_price >= trade['take_profit_2']) or \
               (setup['direction'] == 'SELL' and current_price <= trade['take_profit_2']):
                
                trade['exits'].append({
                    'price': trade['take_profit_2'],
                    'size': GOLD_STRATEGY_PARAMS['PARTIAL_CLOSE_TP2'],
                    'reason': 'TP2'
                })
                
                trade['tp2_hit'] = True
                
                updates.append({
                    'trade_id': trade_id,
                    'action': 'TP2_HIT',
                    'price': trade['take_profit_2'],
                    'message': f"40% closed at TP2 (1:2 RRR)"
                })
        
        # Check TP3
        elif not trade['tp3_hit']:
            if (setup['direction'] == 'BUY' and current_price >= trade['take_profit_3']) or \
               (setup['direction'] == 'SELL' and current_price <= trade['take_profit_3']):
                
                remaining_size = 1.0 - sum(e['size'] for e in trade['exits'])
                trade['exits'].append({
                    'price': trade['take_profit_3'],
                    'size': remaining_size,
                    'reason': 'TP3'
                })
                
                trade['tp3_hit'] = True
                trade['status'] = 'CLOSED'
                pnl = self._calculate_trade_pnl(trade)
                self._close_trade(trade_id, 'TP3', pnl)
                
                updates.append({
                    'trade_id': trade_id,
                    'action': 'TP3_HIT',
                    'price': trade['take_profit_3'],
                    'message': f"Final 30% closed at TP3 (1:3 RRR)",
                    'pnl': pnl
                })
        
        # Check stop loss
        elif (setup['direction'] == 'BUY' and current_price <= trade['current_sl']) or \
             (setup['direction'] == 'SELL' and current_price >= trade['current_sl']):
            
            remaining_size = 1.0 - sum(e['size'] for e in trade['exits'])
            trade['exits'].append({
                'price': trade['current_sl'],
                'size': remaining_size,
                'reason': 'SL'
            })
            
            trade['status'] = 'CLOSED'
            pnl = self._calculate_trade_pnl(trade)
            self._close_trade(trade_id, 'SL', pnl)
            
            updates.append({
                'trade_id': trade_id,
                'action': 'SL_HIT',
                'price': trade['current_sl'],
                'message': f"Stop loss hit",
                'pnl': pnl
            })
        
        return updates
    
    def _manage_btc_trade(self, trade_id: str, trade: Dict, current_price: float) -> List[Dict]:
        """Manage BTC trade."""
        updates = []
        setup = trade['setup']
        
        # Check take profit
        if not trade.get('tp_hit', False):
            if (setup['direction'] == 'BUY' and current_price >= trade['take_profit']) or \
               (setup['direction'] == 'SELL' and current_price <= trade['take_profit']):
                
                trade['exits'].append({
                    'price': trade['take_profit'],
                    'size': 1.0,
                    'reason': 'TP'
                })
                
                trade['tp_hit'] = True
                trade['status'] = 'CLOSED'
                pnl = self._calculate_trade_pnl(trade)
                self._close_trade(trade_id, 'TP', pnl)
                
                updates.append({
                    'trade_id': trade_id,
                    'action': 'TP_HIT',
                    'price': trade['take_profit'],
                    'message': f"Take profit hit",
                    'pnl': pnl
                })
        
        # Check stop loss
        elif (setup['direction'] == 'BUY' and current_price <= trade['current_sl']) or \
             (setup['direction'] == 'SELL' and current_price >= trade['current_sl']):
            
            trade['exits'].append({
                'price': trade['current_sl'],
                'size': 1.0,
                'reason': 'SL'
            })
            
            trade['status'] = 'CLOSED'
            pnl = self._calculate_trade_pnl(trade)
            self._close_trade(trade_id, 'SL', pnl)
            
            updates.append({
                'trade_id': trade_id,
                'action': 'SL_HIT',
                'price': trade['current_sl'],
                'message': f"Stop loss hit",
                'pnl': pnl
            })
        
        return updates
    
    def _calculate_trade_pnl(self, trade: Dict) -> float:
        """Calculate trade P&L."""
        setup = trade['setup']
        avg_entry = trade['entries'][0]['price']
        
        total_value = 0
        total_size = 0
        
        for exit in trade['exits']:
            total_value += exit['price'] * exit['size']
            total_size += exit['size']
        
        if total_size == 0:
            return 0
        
        avg_exit = total_value / total_size
        
        if setup['direction'] == 'BUY':
            pips = (avg_exit - avg_entry) * (10 if setup['symbol'] == 'XAUUSD' else 1)
        else:
            pips = (avg_entry - avg_exit) * (10 if setup['symbol'] == 'XAUUSD' else 1)
        
        return pips
    
    def _close_trade(self, trade_id: str, reason: str, pnl: float):
        """Close trade."""
        trade = self.active_trades[trade_id]
        symbol = trade['setup']['symbol']
        
        self.daily_stats[symbol]['pips'] += pnl
        if pnl > 0:
            self.daily_stats[symbol]['won'] += 1
        else:
            self.daily_stats[symbol]['lost'] += 1
        
        self.completed_trades.append({
            'id': trade_id,
            'setup': trade['setup'],
            'opened_at': trade['opened_at'],
            'closed_at': get_strategy_time(),
            'close_reason': reason,
            'pnl': pnl
        })
        
        del self.active_trades[trade_id]
    
    def get_daily_report(self) -> Dict:
        """Get daily report."""
        gold_win_rate = (self.daily_stats['XAUUSD']['won'] / self.daily_stats['XAUUSD']['trades'] * 100) if self.daily_stats['XAUUSD']['trades'] > 0 else 0
        btc_win_rate = (self.daily_stats['BTCUSD']['won'] / self.daily_stats['BTCUSD']['trades'] * 100) if self.daily_stats['BTCUSD']['trades'] > 0 else 0
        
        return {
            'date': get_strategy_time().strftime('%Y-%m-%d'),
            'gold_trades': self.daily_stats['XAUUSD']['trades'],
            'gold_won': self.daily_stats['XAUUSD']['won'],
            'gold_lost': self.daily_stats['XAUUSD']['lost'],
            'gold_win_rate': gold_win_rate,
            'gold_pips': self.daily_stats['XAUUSD']['pips'],
            'btc_trades': self.daily_stats['BTCUSD']['trades'],
            'btc_won': self.daily_stats['BTCUSD']['won'],
            'btc_lost': self.daily_stats['BTCUSD']['lost'],
            'btc_win_rate': btc_win_rate,
            'btc_pips': self.daily_stats['BTCUSD']['pips'],
            'active_trades': len(self.active_trades),
            'completed_trades': len(self.completed_trades)
        }
    
    def reset_daily_stats(self):
        """Reset daily stats."""
        self.daily_stats = {
            'XAUUSD': {'trades': 0, 'won': 0, 'lost': 0, 'pips': 0.0, 'max_trades': GOLD_STRATEGY_PARAMS['MAX_TRADES_PER_DAY']},
            'BTCUSD': {'trades': 0, 'won': 0, 'lost': 0, 'pips': 0.0, 'max_trades': BTC_FAST_STRATEGY_PARAMS['MAX_TRADES_PER_DAY']}
        }
        self.completed_trades = []

# =============================================
# TELEGRAM NOTIFIER (DUAL STRATEGY)
# =============================================

class TelegramNotifier:
    """Handles Telegram notifications for both strategies."""
    
    def __init__(self):
        self.bot_token = TELEGRAM_BOT_TOKEN
        self.chat_id = TELEGRAM_CHAT_ID
        self.base_url = f"https://api.telegram.org/bot{self.bot_token}"
        
        # Initialize components
        self.gold_strategy = GoldCriticalLevelStrategy()
        self.btc_strategy = BTCFastStrategy()
        self.data_fetcher = DataFetcher()
        self.trade_manager = TradeManager()
        
        self.last_scan_time = {
            'XAUUSD': None,
            'BTCUSD': None
        }
        self.connection_sent = False
    
    def send_message(self, text: str) -> bool:
        """Send message to Telegram."""
        if not SEND_TO_TELEGRAM:
            return False
        
        try:
            send_url = f"{self.base_url}/sendMessage"
            payload = {
                'chat_id': self.chat_id,
                'text': text,
                'parse_mode': 'HTML',
                'disable_web_page_preview': True
            }
            
            response = requests.post(send_url, json=payload, timeout=10)
            return response.status_code == 200
        except Exception as e:
            print(f"⚠️ Telegram send error: {e}")
            return False
    
    def send_connection_message(self):
        """Send connection confirmation message."""
        message = """
🚀 <b>DUAL STRATEGY TRADING BOT CONNECTED</b>
━━━━━━━━━━━━━━━━━━━━━

✅ <b>Strategies Active:</b>
1. <b>GOLD (XAUUSD) - My Exact Strategy</b>
   • Critical Level Reaction
   • Max 2 trades/day
   • Min 1:2 Risk/Reward
   • 65%+ Probability Required

2. <b>BITCOIN (BTCUSD) - Fast Strategy</b>
   • Quick scalps on lower TFs
   • Up to 20 trades/day
   • Min 1:1.5 Risk/Reward
   • 60%+ Probability Required

📊 <b>Trading Hours:</b> 08:00-21:00 GMT
⚡ <b>Bot Started:</b> {time}

━━━━━━━━━━━━━━━━━━━━━
📈 <b>Ready to scan for opportunities...</b>
        """.format(time=get_strategy_time().strftime('%Y-%m-%d %H:%M:%S GMT')).strip()
        
        if self.send_message(message):
            self.connection_sent = True
            return True
        return False
    
    def send_trade_signal(self, setup: Dict) -> bool:
        """Send trade signal."""
        if setup['symbol'] in self.trade_manager.active_symbols:
            print(f"⚠️ Skipping {setup['symbol']} - active trade exists")
            return False
        
        if setup['strategy_type'] == 'GOLD':
            return self._send_gold_signal(setup)
        else:
            return self._send_btc_signal(setup)
    
    def _send_gold_signal(self, setup: Dict) -> bool:
        """Send Gold trade signal."""
        direction_emoji = "🟢" if setup['direction'] == 'BUY' else "🔴"
        
        message = f"""
{direction_emoji} <b>GOLD TRADE SIGNAL (My Strategy)</b>
━━━━━━━━━━━━━━━━━━━━━

<b>Entry Zone:</b> {setup['entry_zone']['lower']:.2f} - {setup['entry_zone']['upper']:.2f}
<b>Optimal Entry:</b> <code>{setup['entry_zone']['optimal']:.2f}</code>

<b>Stop Loss:</b> <code>{setup['stop_loss']:.2f}</code>
<b>Take Profit 1 (30%):</b> <code>{setup['take_profit_1']:.2f}</code> (1:1)
<b>Take Profit 2 (40%):</b> <code>{setup['take_profit_2']:.2f}</code> (1:2)
<b>Take Profit 3 (30%):</b> <code>{setup['take_profit_3']:.2f}</code> (1:3)

<b>Risk:</b> {setup['risk']:.1f} points
<b>Risk/Reward:</b> 1:{setup['risk_reward_2']:.1f}
<b>Probability:</b> {setup['probability']:.0f}%
<b>Confidence:</b> {setup['confidence']}

<b>Market:</b>
• Trend: {setup['trend']}
• Structure: {setup['structure']}
• Setup: {setup['setup_type']}
        """.strip()
        
        if self.send_message(message):
            trade_id = self.trade_manager.open_trade(setup)
            if trade_id:
                print(f"✅ Gold trade opened: {trade_id}")
                return True
        
        return False
    
    def _send_btc_signal(self, setup: Dict) -> bool:
        """Send BTC trade signal."""
        direction_emoji = "🟢" if setup['direction'] == 'BUY' else "🔴"
        
        message = f"""
{direction_emoji} <b>BTC FAST TRADE SIGNAL</b>
━━━━━━━━━━━━━━━━━━━━━

<b>Entry Zone:</b> {setup['entry_zone']['lower']:.2f} - {setup['entry_zone']['upper']:.2f}
<b>Optimal Entry:</b> <code>{setup['entry_zone']['optimal']:.2f}</code>

<b>Stop Loss:</b> <code>{setup['stop_loss']:.2f}</code>
<b>Take Profit:</b> <code>{setup['take_profit']:.2f}</code>

<b>Risk:</b> ${setup['risk']:.2f}
<b>Risk/Reward:</b> 1:{setup['risk_reward']:.1f}
<b>Probability:</b> {setup['probability']:.0f}%
<b>Confidence:</b> {setup['confidence']}

<b>Strategy:</b> Fast Scalp
<b>Setup:</b> {setup['setup_type']}
<b>Trend:</b> {setup['trend']}
        """.strip()
        
        if self.send_message(message):
            trade_id = self.trade_manager.open_trade(setup)
            if trade_id:
                print(f"✅ BTC trade opened: {trade_id}")
                return True
        
        return False
    
    def send_trade_update(self, update: Dict) -> bool:
        """Send trade update."""
        action_emojis = {
            'TP1_HIT': '🎯 TP1 Hit',
            'TP2_HIT': '✅ TP2 Hit', 
            'TP3_HIT': '🏆 TP3 Hit',
            'TP_HIT': '✅ TP Hit',
            'SL_HIT': '💥 Stop Loss'
        }
        
        emoji = action_emojis.get(update['action'], '📊')
        
        message = f"""
{emoji} <b>{update['action'].replace('_', ' ')}</b>
━━━━━━━━━━━━━━━━━━━━━

<b>Trade:</b> {update['trade_id']}
<b>Price:</b> <code>{update['price']:.2f}</code>

{update['message']}
        """.strip()
        
        if 'pnl' in update:
            pnl_emoji = "📈" if update['pnl'] > 0 else "📉" if update['pnl'] < 0 else "⚪"
            message += f"\n\n{pnl_emoji} <b>P&L:</b> {update['pnl']:+.1f} pips"
        
        return self.send_message(message)
    
    def send_daily_report(self) -> bool:
        """Send daily report."""
        report = self.trade_manager.get_daily_report()
        
        message = f"""
📊 <b>DAILY TRADING REPORT</b>
<b>Date:</b> {report['date']}
━━━━━━━━━━━━━━━━━━━━━

<b>GOLD (My Strategy):</b>
• Trades: {report['gold_trades']} ({report['gold_won']}W/{report['gold_lost']}L)
• Win Rate: {report['gold_win_rate']:.1f}%
• P&L: {report['gold_pips']:+.1f} pips

<b>BITCOIN (Fast Strategy):</b>
• Trades: {report['btc_trades']} ({report['btc_won']}W/{report['btc_lost']}L)
• Win Rate: {report['btc_win_rate']:.1f}%
• P&L: {report['btc_pips']:+.1f} pips

<b>Summary:</b>
• Active Trades: {report['active_trades']}
• Completed Today: {report['completed_trades']}
• Total P&L: {report['gold_pips'] + report['btc_pips']:+.1f} pips
        """.strip()
        
        return self.send_message(message)
    
    def scan_for_setups(self) -> List[Dict]:
        """Scan for setups for both strategies."""
        setups = []
        
        # Scan Gold
        if self._should_scan('XAUUSD', GOLD_STRATEGY_PARAMS['SCAN_INTERVAL_MINUTES'] * 60):
            gold_setup = self._scan_gold()
            if gold_setup:
                setups.append(gold_setup)
        
        # Scan BTC
        if self._should_scan('BTCUSD', BTC_FAST_STRATEGY_PARAMS['SCAN_INTERVAL_SECONDS']):
            btc_setup = self._scan_btc()
            if btc_setup:
                setups.append(btc_setup)
        
        return setups
    
    def _should_scan(self, symbol: str, interval_seconds: int) -> bool:
        """Check if should scan for symbol."""
        if symbol == 'XAUUSD' and not is_trading_hours():
            return False
        
        last_scan = self.last_scan_time.get(symbol)
        if last_scan and (get_strategy_time() - last_scan).seconds < interval_seconds:
            return False
        
        return True
    
    def _scan_gold(self) -> Optional[Dict]:
        """Scan for Gold setup."""
        try:
            current_price = self.data_fetcher.get_current_price('XAUUSD')
            if current_price is None:
                return None
            
            df_4h = self.data_fetcher.fetch_data('XAUUSD', '4H')
            if df_4h is None or len(df_4h) < 30:
                return None
            
            levels = self.gold_strategy.identify_critical_levels(df_4h, '4H')
            setup = self.gold_strategy.analyze_for_setup(current_price, levels)
            
            if setup and self.gold_strategy.should_take_trade(setup):
                self.last_scan_time['XAUUSD'] = get_strategy_time()
                return setup
            
            self.gold_strategy.consecutive_no_trades += 1
            self.last_scan_time['XAUUSD'] = get_strategy_time()
            return None
            
        except Exception as e:
            print(f"⚠️ Gold scan error: {e}")
            return None
    
    def _scan_btc(self) -> Optional[Dict]:
        """Scan for BTC setup."""
        try:
            current_price = self.data_fetcher.get_current_price('BTCUSD')
            if current_price is None:
                return None
            
            for timeframe in BTC_FAST_STRATEGY_PARAMS['USE_TIMEFRAMES']:
                df = self.data_fetcher.fetch_data('BTCUSD', timeframe)
                if df is None or len(df) < 20:
                    continue
                
                levels = self.btc_strategy.identify_levels(df, timeframe)
                setup = self.btc_strategy.analyze_for_setup(current_price, levels, timeframe)
                
                if setup and self.btc_strategy.should_take_trade(setup):
                    self.last_scan_time['BTCUSD'] = get_strategy_time()
                    return setup
            
            self.btc_strategy.consecutive_no_trades += 1
            self.last_scan_time['BTCUSD'] = get_strategy_time()
            return None
            
        except Exception as e:
            print(f"⚠️ BTC scan error: {e}")
            return None
    
    def update_trades(self) -> List[Dict]:
        """Update and manage trades."""
        current_prices = {}
        for symbol in ['XAUUSD', 'BTCUSD']:
            price = self.data_fetcher.get_current_price(symbol)
            if price:
                current_prices[symbol] = price
        
        updates = self.trade_manager.check_trade_management(current_prices)
        
        for update in updates:
            self.send_trade_update(update)
        
        return updates

# =============================================
# MAIN DUAL STRATEGY BOT
# =============================================

class DualStrategyTradingBot:
    """Main dual strategy trading bot."""
    
    def __init__(self):
        self.notifier = TelegramNotifier()
        self.running = True
        self.stats = {
            'start_time': get_strategy_time(),
            'gold_setups': 0,
            'btc_setups': 0,
            'gold_trades': 0,
            'btc_trades': 0,
            'updates_sent': 0,
            'last_daily_reset': None
        }
    
    def clear_screen(self):
        os.system('cls' if os.name == 'nt' else 'clear')
    
    def display_dashboard(self):
        """Display trading dashboard."""
        self.clear_screen()
        
        print("╔══════════════════════════════════════════════════════════════════════╗")
        print("║                  DUAL STRATEGY TRADING BOT                         ║")
        print(f"║               {get_strategy_time().strftime('%Y-%m-%d %H:%M:%S'):<44}║")
        print("╚══════════════════════════════════════════════════════════════════════╝")
        print()
        
        # Prices
        print("💰 MARKET PRICES")
        print("═" * 70)
        gold_price = self.notifier.data_fetcher.get_current_price('XAUUSD')
        btc_price = self.notifier.data_fetcher.get_current_price('BTCUSD')
        
        if gold_price:
            print(f"   GOLD: ${gold_price:,.2f}")
        if btc_price:
            print(f"   BTC: ${btc_price:,.2f}")
        print()
        
        # Statistics
        print("📊 DAILY STATISTICS")
        print("═" * 70)
        report = self.notifier.trade_manager.get_daily_report()
        
        print(f"   GOLD: {report['gold_trades']} trades ({report['gold_won']}W/{report['gold_lost']}L)")
        print(f"         P&L: {report['gold_pips']:+.1f} pips | WR: {report['gold_win_rate']:.1f}%")
        
        print(f"   BTC:  {report['btc_trades']} trades ({report['btc_won']}W/{report['btc_lost']}L)")
        print(f"         P&L: {report['btc_pips']:+.1f} pips | WR: {report['btc_win_rate']:.1f}%")
        
        print(f"\n   Active: {report['active_trades']} trades")
        print(f"   Completed: {report['completed_trades']} trades")
        print(f"   Total P&L: {report['gold_pips'] + report['btc_pips']:+.1f} pips")
        print()
        
        # Bot stats
        print("🤖 BOT STATISTICS")
        print("═" * 70)
        runtime = get_strategy_time() - self.stats['start_time']
        hours, remainder = divmod(runtime.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        
        print(f"   Runtime: {hours}h {minutes}m")
        print(f"   Gold Setups: {self.stats['gold_setups']}")
        print(f"   BTC Setups: {self.stats['btc_setups']}")
        print(f"   Gold Trades: {self.stats['gold_trades']}")
        print(f"   BTC Trades: {self.stats['btc_trades']}")
        print(f"   Updates: {self.stats['updates_sent']}")
        print()
        
        # Strategy status
        print("🎯 STRATEGY STATUS")
        print("═" * 70)
        print(f"   Gold Scan: Every {GOLD_STRATEGY_PARAMS['SCAN_INTERVAL_MINUTES']} min")
        print(f"   BTC Scan: Every {BTC_FAST_STRATEGY_PARAMS['SCAN_INTERVAL_SECONDS']} sec")
        print(f"   Gold Consecutive No-Trades: {self.notifier.gold_strategy.consecutive_no_trades}")
        print(f"   BTC Consecutive No-Trades: {self.notifier.btc_strategy.consecutive_no_trades}")
        print()
        
        # Active trades
        print("📈 ACTIVE TRADES")
        print("═" * 70)
        active_trades = self.notifier.trade_manager.active_trades
        
        if active_trades:
            for trade_id, trade in active_trades.items():
                symbol = trade['setup']['symbol']
                direction = trade['setup']['direction']
                entry = trade['entries'][0]['price']
                sl = trade['current_sl']
                
                if trade['setup']['strategy_type'] == 'GOLD':
                    tp1 = trade.get('take_profit_1', 'N/A')
                    print(f"   {trade_id}: {symbol} {direction} @ {entry:.2f}")
                    print(f"        SL: {sl:.2f} | TP1: {tp1:.2f}")
                else:
                    tp = trade.get('take_profit', 'N/A')
                    print(f"   {trade_id}: {symbol} {direction} @ {entry:.2f}")
                    print(f"        SL: {sl:.2f} | TP: {tp:.2f}")
        else:
            print(f"   No active trades")
        print()
        
        print("═" * 70)
        print("Ctrl+C to exit | Dual Strategy Bot Running")
        print("=" * 70)
    
    def reset_daily_stats_if_needed(self):
        """Reset daily stats at midnight."""
        now = get_strategy_time()
        
        if self.stats['last_daily_reset'] is None or self.stats['last_daily_reset'].date() != now.date():
            self.notifier.trade_manager.reset_daily_stats()
            self.stats['last_daily_reset'] = now
            print(f"🔄 Daily stats reset for {now.date()}")
    
    async def run(self):
        """Main bot loop."""
        print("🚀 Starting DUAL STRATEGY TRADING BOT...")
        print("=" * 70)
        print("🎯 STRATEGIES ACTIVE:")
        print("1. GOLD - My Exact Critical Level Strategy")
        print("   • Max 2 trades/day • 1:2+ RRR • 65%+ Probability")
        print("2. BTC - Fast Scalping Strategy")
        print("   • Up to 20 trades/day • 1:1.5+ RRR • 60%+ Probability")
        print("=" * 70)
        
        # Send connection message
        if SEND_TO_TELEGRAM and not self.notifier.connection_sent:
            print("🔗 Sending connection message to Telegram...")
            if self.notifier.send_connection_message():
                print("✅ Connection message sent")
            else:
                print("⚠️ Failed to send connection message")
        
        print("\n⚡ Starting trading engine...")
        await asyncio.sleep(2)
        
        try:
            while self.running:
                now = get_strategy_time()
                
                # Reset daily stats at midnight
                self.reset_daily_stats_if_needed()
                
                # Check for daily report at 17:00 GMT
                if now.time().hour == 17 and now.time().minute == 0:
                    if SEND_TO_TELEGRAM:
                        print("📊 Sending daily report...")
                        self.notifier.send_daily_report()
                        await asyncio.sleep(60)
                
                # Scan for setups
                setups = self.notifier.scan_for_setups()
                
                for setup in setups:
                    if setup['strategy_type'] == 'GOLD':
                        self.stats['gold_setups'] += 1
                        print(f"\n🎯 Gold setup found: {setup['direction']} at {setup['entry_zone']['optimal']:.2f}")
                    else:
                        self.stats['btc_setups'] += 1
                        print(f"\n⚡ BTC setup found: {setup['direction']} at {setup['entry_zone']['optimal']:.2f}")
                    
                    if SEND_TO_TELEGRAM:
                        if self.notifier.send_trade_signal(setup):
                            if setup['strategy_type'] == 'GOLD':
                                self.stats['gold_trades'] += 1
                            else:
                                self.stats['btc_trades'] += 1
                            print(f"✅ Signal sent")
                        else:
                            print(f"❌ Failed to send signal")
                
                # Update trades
                updates = self.notifier.update_trades()
                if updates:
                    self.stats['updates_sent'] += len(updates)
                    for update in updates:
                        print(f"\n📢 Update: {update['trade_id']} - {update['action']}")
                
                # Update display every 5 seconds
                self.display_dashboard()
                await asyncio.sleep(5)
                
        except KeyboardInterrupt:
            print(f"\n📊 Session Summary:")
            runtime = get_strategy_time() - self.stats['start_time']
            hours, remainder = divmod(runtime.seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            
            print(f"   Runtime: {hours}h {minutes}m")
            print(f"   Gold Setups: {self.stats['gold_setups']}")
            print(f"   BTC Setups: {self.stats['btc_setups']}")
            print(f"   Gold Trades: {self.stats['gold_trades']}")
            print(f"   BTC Trades: {self.stats['btc_trades']}")
            
            # Send final report
            if SEND_TO_TELEGRAM:
                print(f"\n📊 Sending final report...")
                self.notifier.send_daily_report()
            
            self.running = False
        
        except Exception as e:
            print(f"\n❌ Bot Error: {e}")
            import traceback
            traceback.print_exc()
            self.running = False

# =============================================
# MAIN FUNCTION
# =============================================

def main():
    print("=" * 70)
    print("              DUAL STRATEGY TRADING BOT")
    print("=" * 70)
    print("🎯 This bot runs TWO strategies:")
    print("   1. GOLD - My Exact Critical Level Strategy")
    print("   2. BTC - Fast Scalping Strategy")
    print("=" * 70)
    
    print("\n🔍 Checking dependencies...")
    try:
        import pandas as pd
        import yfinance as yf
        import requests
        import pytz
        
        print(f"✅ pandas {pd.__version__}")
        print(f"✅ yfinance ready")
        print(f"✅ requests ready")
        print(f"✅ pytz ready")
        
        print("\n🚀 Starting in 3 seconds...")
        time.sleep(3)
        
        bot = DualStrategyTradingBot()
        asyncio.run(bot.run())
        
    except ImportError as e:
        print(f"❌ Missing dependency: {e}")
        print("💡 Install: pip install pandas numpy yfinance requests pytz")
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()

# =============================================
# ENTRY POINT
# =============================================

if __name__ == "__main__":
    main()
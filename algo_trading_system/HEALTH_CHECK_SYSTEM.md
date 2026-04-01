# Health Check System Documentation

## Overview

The AlgoGT trading system now includes a comprehensive health check system that monitors all critical components and validates that data is flowing correctly through the entire pipeline.

## What It Monitors

### 1. **Data Flow Status** (Primary Indicators)

The dashboard displays 4 key data flow indicators with real-time status:

#### Upstox API
- **Status**: SENDING DATA / NO DATA
- **Checks**: 
  - WebSocket connection is active
  - Data received within last 10 seconds
  - Error count is acceptable
- **Issues Detected**:
  - WebSocket disconnected
  - No ticks received for >10 seconds
  - High error count

#### Grok AI
- **Status**: RUNNING / STALE
- **Checks**:
  - AI engine is wired and responding
  - Regime data is fresh (<15 minutes old)
  - No errors in regime evaluation
- **Issues Detected**:
  - AI engine not initialized
  - Regime data stale (>15 min)
  - API errors

#### Data Pipeline
- **Status**: ACTIVE / INACTIVE
- **Checks**:
  - DataStitcher receiving ticks
  - Candles being closed
  - Features being computed
- **Issues Detected**:
  - Zero ticks received
  - High tick drop rate (>5%)
  - Pipeline stalled

#### Database
- **Status**: RECORDING / NO SIGNALS
- **Checks**:
  - Database connection healthy
  - Signals being logged today
  - Write operations successful
- **Issues Detected**:
  - Database connection failed
  - No signals recorded today
  - Write errors

### 2. **Component Health** (Detailed Status)

Each system component is monitored individually:

#### Risk Manager
- Kill switch status
- Daily P&L percentage
- Kill reason (if active)

#### Order Executor
- Paper/Live mode status
- Execution capability

#### Position Monitor
- Number of open positions
- Monitoring active

#### Grok AI / Gemini AI
- Current regime
- Confidence level
- Staleness indicator
- Provider type (grok/gemini)

#### Upstox WebSocket
- Connection status
- Last data timestamp
- Error count
- Time since last data

#### Data Stitcher
- Ticks received
- Ticks dropped
- Candles closed
- Drop rate percentage

#### State Reconciler
- Reconciliation count
- Mismatch count
- Ghost position kills
- Suspension status

#### Data Gap Healer
- Current state
- Gap heal count
- Candles injected
- Degraded mode indicator

#### Database
- Connection status
- File path
- Today's signal count

## Health Status Levels

### Overall System Status

- **HEALTHY**: All components operational, all APIs sending data
- **DEGRADED**: 1-2 issues detected, system partially functional
- **CRITICAL**: 3+ issues detected, system may not be trading safely

### Component Status

- **HEALTHY**: Component operational and performing correctly
- **DEGRADED**: Component working but with reduced performance
- **STALE**: Component data is outdated
- **SUSPENDED**: Component temporarily halted trading
- **HALTED**: Component stopped due to kill switch
- **ERROR**: Component encountered an error
- **NOT_WIRED**: Component not initialized (expected during startup)

## API Endpoints

### GET /api/health_check

Returns comprehensive health status:

```json
{
  "timestamp": "2024-01-01T10:30:00Z",
  "overall_status": "healthy",
  "data_flow": {
    "upstox_sending_data": true,
    "grok_running": true,
    "data_pipeline_active": true,
    "database_recording": true,
    "all_apis_healthy": true
  },
  "components": {
    "risk_manager": {
      "status": "healthy",
      "kill_switch": false,
      "daily_pnl_pct": 1.5
    },
    "upstox_websocket": {
      "status": "healthy",
      "connected": true,
      "last_data_ago_sec": 0.5,
      "error_count": 0
    },
    "grok_ai": {
      "status": "healthy",
      "regime": "TRENDING_BULL",
      "confidence": 75,
      "stale": false,
      "provider": "grok"
    },
    "data_stitcher": {
      "status": "healthy",
      "ticks_received": 1523,
      "ticks_dropped": 3,
      "candles_closed": 45,
      "drop_rate_pct": 0.2
    }
  },
  "issues": []
}
```

## Dashboard Display

### Visual Indicators

1. **Pulse Dots**: 
   - Green pulsing = Healthy and active
   - Red solid = Error or no data
   - Yellow pulsing = Warning/degraded
   - Purple pulsing = Reconciling

2. **Status Labels**:
   - Color-coded text showing current state
   - Timestamp showing last update
   - Additional details (e.g., "5.2s ago", "1523 ticks")

3. **Issues Panel**:
   - Only visible when issues detected
   - Lists all current problems
   - Prioritized by severity

### Refresh Rate

- Health check updates every 2 seconds
- Real-time monitoring of all components
- Automatic issue detection and alerting

## Common Issues and Solutions

### "Upstox API not sending data"

**Causes**:
- WebSocket disconnected
- Market closed
- Invalid access token
- Network issues

**Solutions**:
1. Check if market is open (9:15 AM - 3:30 PM IST)
2. Verify UPSTOX_ACCESS_TOKEN in .env
3. Check network connectivity
4. Restart the engine

### "Grok AI not running"

**Causes**:
- GROK_API_KEY not set
- API quota exceeded
- Network timeout
- Regime evaluation failed

**Solutions**:
1. Verify GROK_API_KEY in .env
2. Check xAI API status
3. Review logs for API errors
4. System will use fallback AVOID regime

### "Data pipeline not active"

**Causes**:
- No ticks from WebSocket
- DataStitcher not initialized
- High drop rate

**Solutions**:
1. Check Upstox WebSocket status
2. Review DataStitcher metrics
3. Check for validation errors in logs
4. Verify instrument keys in WATCHLIST

### "High tick drop rate"

**Causes**:
- Invalid tick data
- Price anomalies
- Timestamp issues
- Validation failures

**Solutions**:
1. Review DataStitcher logs
2. Check data quality metrics
3. Verify tick validation rules
4. May indicate data quality issues from broker

## Integration with Kill Switch

The health check system integrates with the kill switch:

1. **Automatic Triggers**:
   - WebSocket latency >999999ms (disabled for testing)
   - Consecutive WebSocket errors ≥3
   - State reconciliation failures

2. **Manual Trigger**:
   - Dashboard "KILL SWITCH" button
   - Immediately halts all trading
   - Flattens open positions

3. **Recovery**:
   - Kill switch requires engine restart
   - Cannot be reset from dashboard
   - Ensures safe shutdown

## Monitoring Best Practices

### Pre-Market (Before 9:15 AM)

- Verify all components show "healthy" or "not_wired"
- Check Upstox WebSocket connects successfully
- Confirm Grok AI initializes with valid regime
- Database should be accessible

### During Market Hours (9:15 AM - 3:30 PM)

- All data flow indicators should be GREEN
- Upstox should show "SENDING DATA"
- Data pipeline should show "ACTIVE"
- Monitor tick drop rate (<5%)
- Watch for regime staleness

### Post-Market (After 3:30 PM)

- Upstox will show "NO DATA" (expected)
- Review daily metrics
- Check for any logged issues
- Run weekend review if needed

## Technical Details

### Health Check Implementation

Location: `dashboard/app.py` - `/api/health_check` endpoint

Key checks:
1. Component initialization status
2. Real-time data flow validation
3. Timestamp freshness checks
4. Error count monitoring
5. Performance metrics tracking

### Data Flow Validation

The system validates data flow at multiple levels:

1. **Tick Level**: WebSocket receives data
2. **Candle Level**: Aggregator closes candles
3. **Feature Level**: FeatureEngine computes indicators
4. **Signal Level**: Strategy generates signals
5. **Execution Level**: Orders placed successfully
6. **Database Level**: Signals logged to DB

### Performance Monitoring

Latency tracking at each stage:
- Tick validation: <1ms
- Candle aggregation: <5ms
- Feature computation: <10ms
- Signal evaluation: <50ms
- Total pipeline: <100ms (warning at >500ms)

## Future Enhancements

Planned improvements:

1. **Historical Health Metrics**:
   - Track uptime percentage
   - Log health check history
   - Generate health reports

2. **Alerting System**:
   - Email/SMS alerts for critical issues
   - Webhook notifications
   - Slack integration

3. **Predictive Monitoring**:
   - Detect degradation trends
   - Predict component failures
   - Proactive issue resolution

4. **Performance Profiling**:
   - Detailed latency breakdown
   - Bottleneck identification
   - Optimization recommendations

## Conclusion

The health check system provides comprehensive monitoring of all trading system components with real-time validation that data is flowing correctly. It enables quick identification of issues and ensures the system is operating safely during market hours.

For issues or questions, review the logs in `logs/` directory or check the dashboard's Issues panel for specific guidance.

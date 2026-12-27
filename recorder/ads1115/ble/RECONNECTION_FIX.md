# BLE Reconnection Fix

## Problem
The Pico does not reconnect after a client loses connection without cleanly shutting down. After an accidental disconnect, the BLE stack retained stale connection state, preventing new clients from connecting until the Pico was rebooted.

## Root Causes
1. **Stale connection handles**: When a client disconnects unexpectedly, the BLE stack may not fully clean up internal state, leaving handles that point to invalid connections.
2. **No dirty-disconnect detection**: The code didn't distinguish between clean and dirty disconnects.
3. **Aggressive notification attempts**: The sender would continue trying to use invalid connection handles, potentially corrupting the BLE stack state.
4. **No recovery window**: There was no grace period to let the BLE stack stabilize after a disconnect.
5. **No connection state tracking**: The code had no way to detect when recovery was complete.

## Solutions Implemented

### 1. Enhanced Disconnect Handling (`_irq` method)
- Added `dirty_disconnect` flag to track unexpected disconnects
- Track `connection_lost_time` to know when recovery is complete
- Log connection events for debugging
- More aggressive cleanup on disconnect (call `_reset_ble_state()`)

### 2. BLE State Reset (`_reset_ble_state()` method)
- Clear cached connection handles and value handles
- Trigger garbage collection to free BLE internal structures
- Executed immediately after disconnect to prevent stale references

### 3. Improved Notification Logic (`_notify_packet` method)
- Check for recent disconnects and skip notifications during recovery window (100ms)
- Detect when notifications fail on a dirty disconnect and clear the stale handle
- Clear `connection_lost_time` only after recovery window expires
- More resilient fallback chain with better error handling

### 4. Recovery Timer in Main Loop
- Periodically check BLE health every 5 seconds
- Clear dirty-disconnect flag after 500ms recovery window
- Log recovery completion
- Prevents premature reconnection attempts while BLE stack is unstable

### 5. Resilient Sender Worker
- Track consecutive send failures
- Reset failure counter during idle periods when no data is being sent
- Back off with increased sleep on repeated failures
- Suppress excessive error logging after initial failures
- Prevents tight error loops that could affect sampling

## Key Changes

### Connection Tracking
```python
self.last_connect_time = 0
self.last_disconnect_time = 0
self.connection_lost_time = None      # Time of unexpected disconnect
self.dirty_disconnect = False          # Flag for unexpected disconnect
```

### Disconnect Processing
```python
elif event == IRQ_CENTRAL_DISCONNECT:
    self.connected = False
    self.last_disconnect_time = time.ticks_ms()
    self.connection_lost_time = time.ticks_ms()  # Record disconnect time
    old_handle = self.conn_handle
    self.conn_handle = None
    self.dirty_disconnect = True  # Mark as dirty (unexpected)
    self._reset_ble_state()  # Clean up immediately
    self.advertise()  # Resume advertising
```

### Recovery Grace Period
- **100ms**: Skip notifications after disconnect
- **500ms**: Full recovery window before clearing dirty flag
- **5000ms**: Health check interval

## Benefits
1. **Automatic recovery**: Clients can now reconnect without rebooting the Pico
2. **Graceful degradation**: Data collection continues even if BLE temporarily fails
3. **Better debugging**: Added logging shows connection/disconnection events
4. **Resilient sender**: Background sender worker won't crash or corrupt state on errors
5. **Resource cleanup**: Garbage collection and handle clearing prevent memory leaks

## Testing Recommendations
1. Connect a client and verify data transmission works
2. Abruptly disconnect the client (kill the browser, disable BLE on phone, etc.)
3. Reconnect the same or different client within 10 seconds
4. Verify data transmission resumes without Pico reboot
5. Repeat step 2-4 multiple times to test recovery reliability
6. Monitor the console output for connection/disconnection logging

## Implementation Details

### Why Multiple Notification Fallbacks?
MicroPython BLE implementations vary significantly across firmware versions and boards.
The code tries multiple approaches (aioble direct, aioble with handle, low-level gatts_notify)
to maximize compatibility.

### Why Garbage Collection on Disconnect?
The MicroPython BLE stack uses internal structures that may not be freed when a connection
closes unexpectedly. Explicitly triggering garbage collection helps reclaim memory and 
reset BLE internal state more reliably.

### Why 500ms Recovery Window?
- 100ms: Minimum for notification buffer flush
- 500ms: Gives BLE stack time to process advertising and settle
- Higher than typical disconnect-to-new-connect latency but fast enough for user experience

### Why Failure Backoff in Sender?
The sender runs on the second core. If it fails continuously, it could:
- Cause core lock contention with the sampling core
- Corrupt the BLE stack with rapid error attempts
- Accumulate stale data in the queue

Backing off on failures allows the main core to handle recovery while keeping
the sender thread responsive.

## Debugging
If reconnection still fails, check the console output for:
1. "BLE: Client disconnected" - confirms disconnect event was received
2. "BLE: Recovery complete" - confirms recovery window expired
3. "BLE sender error" - indicates sender thread encountered an error
4. "BLE: Notify failed on dirty disconnect" - indicates handle was stale

Enable more verbose logging by adding print statements in `_notify_packet` if needed.

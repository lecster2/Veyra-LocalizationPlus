// SPDX-License-Identifier: GPL-3.0-only
#include "../../src/ui/GameSubCreditWatchdog.h"

#include <cstdio>

using veyra::ui::GameSubCreditWatchdog;

static bool hostStallWithQueuedCredit() {
    GameSubCreditWatchdog watchdog;
    watchdog.tick(0, false);
    watchdog.progress(0); // Send the first PCM block.
    watchdog.tick(20, true);
    // Timer callback runs first after the UI was blocked. The healthy worker's
    // credit is waiting for readyReadStandardOutput on that same event loop.
    if (watchdog.tick(4020, true).timedOut) return false;
    watchdog.progress(4021); // Drain the credit after the delayed timer.
    return !watchdog.tick(4040, false).timedOut;
}

static bool workerStallWithResponsiveHost() {
    GameSubCreditWatchdog watchdog;
    watchdog.tick(0, false);
    watchdog.progress(0);
    for (int ms = 20; ms < 3000; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    return watchdog.tick(3000, true).timedOut;
}

static bool workerStallAcrossHostStall() {
    GameSubCreditWatchdog watchdog;
    watchdog.tick(0, false);
    watchdog.progress(0);
    for (int ms = 20; ms <= 1000; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    const auto resumed = watchdog.tick(6000, true);
    if (resumed.timedOut || resumed.tickGapMs != 5000 || resumed.creditAgeMs != 6000 ||
        resumed.observedWaitMs != 1000) return false;
    for (int ms = 6020; ms < 8000; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    return watchdog.tick(8000, true).timedOut;
}

static bool graceAllowsLateCreditNearDeadline() {
    GameSubCreditWatchdog watchdog;
    watchdog.tick(0, false);
    watchdog.progress(0);
    for (int ms = 20; ms < 3000; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    if (watchdog.tick(6000, true).timedOut) return false;
    // Even an almost exhausted budget must allow the resumed event loop to
    // deliver the credit, including when it only acknowledges part of the PCM.
    if (watchdog.tick(6020, true).timedOut || watchdog.tick(6100, true).timedOut) return false;
    watchdog.acknowledge(6101);
    for (int ms = 6120; ms <= 9100; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    return watchdog.tick(9120, true).timedOut;
}

static bool idleAndFreshWork() {
    GameSubCreditWatchdog watchdog;
    watchdog.tick(0, false);
    watchdog.progress(0);
    watchdog.acknowledge(20);
    if (watchdog.tick(20, false).timedOut || watchdog.tick(120000, false).timedOut) return false;
    watchdog.progress(120000);
    for (int ms = 120020; ms < 123000; ms += 20)
        if (watchdog.tick(ms, true).timedOut) return false;
    return watchdog.tick(123000, true).timedOut;
}

static bool boundedRetriesAndRecovery() {
    GameSubCreditWatchdog watchdog;
    if (watchdog.nextRetryDelayMs() != 5000) return false;
    watchdog.resetWorker();
    watchdog.acknowledge(10000);
    // A single successful response cannot restart an infinite retry loop.
    if (watchdog.nextRetryDelayMs() != 15000) return false;
    watchdog.resetWorker();
    if (watchdog.nextRetryDelayMs() != 30000 || watchdog.nextRetryDelayMs() != 0) return false;
    watchdog.reset();
    if (watchdog.nextRetryDelayMs() != 5000) return false;
    watchdog.resetWorker();
    watchdog.acknowledge(10000);
    watchdog.acknowledge(70000);
    return watchdog.nextRetryDelayMs() == 5000;
}

int main() {
    const struct { const char* name; bool (*test)(); } cases[] = {
        {"healthy worker credit queued during UI stall", hostStallWithQueuedCredit},
        {"nonresponsive worker with responsive UI", workerStallWithResponsiveHost},
        {"nonresponsive worker across UI stall", workerStallAcrossHostStall},
        {"resume grace and partial credit progress", graceAllowsLateCreditNearDeadline},
        {"idle time and fresh work", idleAndFreshWork},
        {"bounded retry backoff and healthy recovery", boundedRetriesAndRecovery},
    };
    for (const auto& test : cases) {
        if (!test.test()) {
            std::fprintf(stderr, "FAIL: %s\n", test.name);
            return 1;
        }
        std::printf("PASS: %s\n", test.name);
    }
    return 0;
}

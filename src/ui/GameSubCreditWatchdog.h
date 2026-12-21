// SPDX-License-Identifier: GPL-3.0-only
#pragma once

#include <algorithm>
#include <cstdint>

namespace veyra::ui {

// The worker returns byte credits on the controller's event loop.
class GameSubCreditWatchdog {
public:
    static constexpr std::int64_t timeoutMs = 3000;
    static constexpr std::int64_t stalledTickMs = 250;
    static constexpr std::int64_t resumeGraceMs = 250;
    static constexpr std::int64_t recoveryMs = 60000;

    struct Check {
        bool timedOut = false;
        std::int64_t tickGapMs = 0;
        std::int64_t creditAgeMs = 0;
        std::int64_t observedWaitMs = 0;
    };

    void resetWorker() {
        lastTickMs_ = lastProgressMs_ = healthySinceMs_ = -1;
        observedWaitMs_ = resumeAfterMs_ = 0;
    }

    void reset() { *this = {}; }

    void progress(std::int64_t now) {
        lastProgressMs_ = now;
        observedWaitMs_ = 0;
    }

    void acknowledge(std::int64_t now) {
        progress(now);
        if (healthySinceMs_ < 0) healthySinceMs_ = now;
        if (now - healthySinceMs_ >= recoveryMs) retries_ = 0;
    }

    Check tick(std::int64_t now, bool pending) {
        const auto previousTick = lastTickMs_;
        const auto gap = previousTick < 0 ? 0 : now - previousTick;
        lastTickMs_ = now;
        const auto age = pending && lastProgressMs_ >= 0 ? now - lastProgressMs_ : 0;
        if (!pending) {
            observedWaitMs_ = 0;
            return {false, gap, age, 0};
        }
        // A substantially delayed timer means the host could not service
        // readyReadStandardOutput either. Do not spend the credit budget on
        // that interval, and give queued process events time to run on resume.
        if (gap >= stalledTickMs) {
            resumeAfterMs_ = now + resumeGraceMs;
        } else if (previousTick >= 0 && lastProgressMs_ >= 0) {
            observedWaitMs_ += std::max<std::int64_t>(0, now - std::max(previousTick, lastProgressMs_));
        }
        return {observedWaitMs_ >= timeoutMs && now >= resumeAfterMs_, gap, age, observedWaitMs_};
    }

    // Retry credit stalls only, with a bounded backoff. A fresh worker must
    // return credits for a sustained period before replenishing the budget.
    std::int64_t nextRetryDelayMs() {
        healthySinceMs_ = -1;
        constexpr std::int64_t delays[] = {5000, 15000, 30000};
        if (retries_ >= 3) return 0;
        return delays[retries_++];
    }

private:
    std::int64_t lastTickMs_ = -1;
    std::int64_t lastProgressMs_ = -1;
    std::int64_t observedWaitMs_ = 0;
    std::int64_t resumeAfterMs_ = 0;
    std::int64_t healthySinceMs_ = -1;
    unsigned retries_ = 0;
};

} // namespace veyra::ui

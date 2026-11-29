# Independent review

**ACCEPT** for revision `1f4ab7fa9f3791b91ddbdbbe08a6b4a471a61aef`. I used a clean checkout, the written review record, and its offline dependencies. The recorded commands worked verbatim. A fresh Rust build reproduced accepted application revision `2c05796bd4988bd9efd9b26684588b55c5441a3b648072711d5e34404804c588` and Wasm SHA-256 `a149580f0472606430934ee880ddc8ed49aa878f0bc24e880fb7094cc8d7a61a`. Compiler source, lockfile, policy and schema matched the specified baseline. Debug compiler executable hashes differed between build directories; the Wasm bytes and native library hash matched. The hash-locked offline wheel installed in a fresh environment. Actual Pyright 1.1.408 checked six files with zero diagnostics.

| Runtime | Launch to ready / ready-to-first-booking¹, p50 ms | Launch to first successful reply, p50 / p95 ms | Low / hot successful bookings/s | Hot round trip, p50 / p95 ms | Hot writer held, p50 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Embedded Wasmtime | 23.67 / 23.78 | 47.44 / 49.68 | 1,058.3 / 443.0 | 1.416 / 2.302 | 0.240 |
| Reused Node | 23.61 / 71.25 | 94.94 / 96.68 | 1,039.6 / 406.1 | 2.173 / 2.419 | 0.290 |
| Python | 23.63 / 12.64 | 36.26 / 36.79 | 1,098.3 / 451.8 | 1.386 / 2.261 | 0.193 |

¹ The first booking is timed from send to parsed reply. Total time includes the gap after ready.

I independently recomputed the figures from raw events, checked integrity and reopened ownership on all 108 cold and 36 warm databases. Each arm produced 36 successful cold bookings, 144 low-load bookings, and 72 hot bookings plus 72 correctly attributed conflicts. There were zero busy replies and errors. Across 72 hot pairs per arm the losing client's wait intersected the peer's writer interval in 49, 50 and 51 pairs, respectively. Node had one slow round of 304.3 successful bookings/s versus 430.3–440.5 for its other five. The original Node result of 436.8 bookings/s lies within those ordinary rounds. The independent rerun supports the cold-start finding, while the two runs give different estimates of the warm gap.

My separate probe watched the Wasmtime native binding in a service with child launches blocked. It observed the native library, the canonical module bytes at construction, one native instantiation and five native function calls using one store and two cached function handles, including both booking and cancellation. The warm host continued correctly after I replaced the file with invalid bytes. A fresh host on those bytes reported a policy error, left the requested seat free, and booked it on retry in the same process after restoring the artifact.

I held an independent SQLite writer until two service processes both traced BEGIN IMMEDIATE. Releasing it yielded one booked owner and one agreeing conflict. I checked cancellation by the losing customer, owner confirmation, rebooking and restarted service reads against independently reopened rows. The shared verifier also reproduced real booking and cancellation traps, rollback on deferred commit failure, busy timeout, and worker interruption. The three arms used the same transaction path, SQLite 3.54.1, schema, WAL, FULL synchronous mode, 1500 ms timeout and no retry. The application handles replies and rollback, while committed exclusivity rests on SQLite.

The comparisons cover this host, this workload, and these finite schedules with warmed filesystem caches. An embedded native crash can terminate the service, while the worker permits process isolation. Nothing necessary for the review depended on the implementing chat. The reviewed checkout remained clean after testing.

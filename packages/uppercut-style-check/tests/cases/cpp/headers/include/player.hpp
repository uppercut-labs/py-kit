#ifndef SAMPLE_PLAYER_H /* expect: CPP024 */
#define SAMPLE_PLAYER_H

using namespace std; /* expect: CPP044 */

/* Puts the player back at the start. */
void player_reset();
void player_stop(); /* expect: CPP030 */

#endif

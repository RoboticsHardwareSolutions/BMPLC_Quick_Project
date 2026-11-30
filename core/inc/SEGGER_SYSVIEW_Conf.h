/*********************************************************************
*                   (c) SEGGER Microcontroller GmbH                  *
*                        The Embedded Experts                        *
*                           www.segger.com                           *
**********************************************************************
*                                                                    *
*         SEGGER SystemView  * Real-time application analysis        *
*              https://github.com/SEGGERMicro/SystemView             *
*                                                                    *
**********************************************************************

---------------------------END-OF-HEADER------------------------------

Purpose : SEGGER SystemView configuration file, rhs project copy.
          Deviates from thirdparty/SystemView/Config/SEGGER_SYSVIEW_Conf.h
          only in SEGGER_SYSVIEW_RTT_BUFFER_SIZE (defaults/ConfDefaults.h
          cover everything else for Cortex-M3/M7).
*/

#ifndef SEGGER_SYSVIEW_CONF_H
#define SEGGER_SYSVIEW_CONF_H

#if !(defined SEGGER_SYSVIEW_SECTION) && (defined SEGGER_RTT_BUFFER_SECTION)
  #define SEGGER_SYSVIEW_SECTION                  SEGGER_RTT_BUFFER_SECTION
#endif

/* Scheduler-event rate wants more headroom than the 1024 B default sized
   for a plain text log channel (measured guidance: 2048-8192) -- but that's
   only affordable on boards with RAM to spare (RHS_SYSVIEW_BUFFER_SIZE,
   set per board under toolchains/; BMPLC_M's 64 KB SRAM is already
   tight and keeps the library default). */
#ifdef RHS_SYSVIEW_BUFFER_SIZE
#define SEGGER_SYSVIEW_RTT_BUFFER_SIZE             RHS_SYSVIEW_BUFFER_SIZE
#endif

#endif  // SEGGER_SYSVIEW_CONF_H

/*************************** End of file ****************************/

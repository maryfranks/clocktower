export type ReferenceTermId = "time-ball-circuit" | "marine-chronometer" | "master-regulator";

export interface ReferenceConcept {
  id: ReferenceTermId;
  term: string;
  definition: string;
}

export interface FurtherReadingLink {
  title: string;
  source: string;
  url: string;
}

export interface ReferenceManualContent {
  title: string;
  introParagraphs: readonly string[];
  keyConcepts: readonly ReferenceConcept[];
  furtherReading: readonly FurtherReadingLink[];
}

export const REFERENCE_CONTENT: ReferenceManualContent = {
  title: "Harbor Master-Clock Towers & Time-Ball Stations",
  introParagraphs: [
    "Before radio broadcasts and GPS satellites existed, finding a ship's east-west position (longitude) at sea depended on knowing the exact time at a fixed reference port. Every degree of longitude equals four minutes of time, so a ship's clock drifting by even a few seconds meant miles of navigational error on open water. While anchored in port, navigators calibrated their onboard marine chronometers by watching a harbor time-ball station. At a published hour each day, most famously 13:00 at Greenwich, a large painted wood-and-metal sphere mounted on a tall roof mast dropped down a vertical pole. Sailors watched through spyglasses from deck and noted the exact moment the ball began its fall, using that visual signal to measure how fast or slow their ship's clock was running before setting sail.",
    "Inside a working nineteenth-century master-clock tower, precision clockwork and early electrical telegraphy worked side by side. A temperature-compensated pendulum regulator kept master time inside a protected inner chamber, while heavy iron weights suspended on cables down a central shaft provided the gravity power to turn the gear trains and wind the mechanism. Minutes before the drop, an attendant cranked the heavy ball to the top of the mast, where an electromagnet latched it in place. When the master clock's hands reached the exact second, a relay closed an electrical circuit to the roof, cutting power to the magnet so the ball fell cleanly under gravity while a return signal logged the drop in the station's register.",
    "Every tower relied on four coordinated subsystems to keep and distribute accurate time. In the central switchboard room, an attendant monitored incoming telegraph lines and routed electrical impulses out to the tower's circuits. Deep in the masonry shaft, a heavy pendulum and suspended iron weights stored potential energy and kept steady time between electrical beats. Above it, a toothed escapement gear metered that stored weight energy into discrete, measured ticks so the hands advanced at an exact rate. Finally, a chime regulator governed the auxiliary striking train and electrical impulse register, ringing the harbor bells on the hour and recording when each signal fired.",
  ],
  keyConcepts: [
    {
      id: "time-ball-circuit",
      term: "Harbor Time-Ball Circuit",
      definition:
        "The electrical relay loop connecting a master clock inside the tower to an electromagnet on a roof mast. At a scheduled hour each day, the master clock closes a contact that cuts power to the magnet, releasing a heavy painted sphere down a vertical pole so ships anchored in the harbor can note the exact second.",
    },
    {
      id: "marine-chronometer",
      term: "Marine Chronometer",
      definition:
        "A precision mechanical timepiece carried aboard ships to keep the exact time of a fixed reference port (such as Greenwich) at sea. Navigators compared local solar noon against chronometer time to calculate their east-west longitude.",
    },
    {
      id: "master-regulator",
      term: "Master Regulator",
      definition:
        "A high-precision pendulum clock kept inside a temperature-stable chamber to govern secondary dials and time-ball relays across a building or harbor. Through regular electrical impulses, the master regulator keeps distant mechanisms synchronized to astronomical time.",
    },
  ],
  furtherReading: [
    {
      title: "The Greenwich Time Ball",
      source: "Royal Museums Greenwich",
      url: "https://www.rmg.co.uk/stories/time/greenwich-time-ball-one-time-all",
    },
    {
      title: "National Association of Watch & Clock Collectors",
      source: "NAWCC",
      url: "https://www.nawcc.org/",
    },
    {
      title: "Time ball",
      source: "Wikipedia",
      url: "https://en.wikipedia.org/wiki/Time_ball",
    },
    {
      title: "Master clock",
      source: "Wikipedia",
      url: "https://en.wikipedia.org/wiki/Master_clock",
    },
  ],
};

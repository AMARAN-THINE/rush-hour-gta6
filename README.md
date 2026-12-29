# Rush Hour

Berserk traffic for GTA VI story mode: driverless muscle cars and tow trucks launch at you along the nearest roads at 250 km/h. Cars that miss you or get stuck go back on a road for another run. Wrecks are cleared and replaced.

**Inspired by [Carmageddon for GTA IV](https://www.moddb.com/mods/gtaiv-carmageddon)**, the classic mod where every car accelerates out of control. If you've been looking for a Carmageddon-style mod for GTA 6, this is that idea, written from scratch with no code or files from the original.

**Early version, Linux only.** It runs outside the game, reaches into the running process and needs root. It has had a few minutes of testing on one PC. A normal plugin version is planned.

## You need

- Linux, Python 3, `sudo`
- GTA VI **1.0.2.1** running through larp. It checks the build and stops if it's different.
- Story mode only. Don't use it online.

## Use it

```sh
git clone https://github.com/AMARAN-THINE/rush-hour-gta6
cd rush-hour-gta6
./rush_hour.py on            # 12 cars at 70 m/s (250 km/h)
./rush_hour.py on 120 20     # 20 cars at 430 km/h (20 is the most it allows)
./rush_hour.py on 40 6       # calmer
./rush_hour.py show          # what it's doing
./rush_hour.py off           # stop, and remove its cars
```

**Back up your save first.** Then stand near some roads: it uses ones about 45 to 220 m from you.

## Good to know

- You can be hurt. That's the point.
- Get into one of the cars and it's yours.
- Turn it off before missions. It doesn't know when one is running.
- It only makes its own cars. It doesn't change the game's traffic.
- It changes nothing on disk, but like any mod that touches a running game, it can crash it.

## Licence

MIT. See [THIRD-PARTY.md](THIRD-PARTY.md) for the work it builds on.

Not affiliated with or endorsed by Rockstar Games, Take-Two Interactive, the GTA IV Carmageddon mod's author or the owners of the Carmageddon games. No game files are included.

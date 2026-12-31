using System;
using System.Windows.Forms;
using GTA5AutoPilot;

class DrivingRulesTest
{
    static void Require(bool ok, string name) { if (!ok) throw new Exception(name); }
    // A line 1000 m east, then 1000 m north. The car is `done` metres along it.
    static Spot OnLine(float at) => at <= 1000 ? new Spot(at + 5000, 0, 0) : new Spot(6000, at - 1000, 0);

    static LineFollower.Line LineFrom(float done, bool clamps = false) => (float metres, out Spot spot) =>
    {
        spot = OnLine(System.Math.Min(done + metres, 2000));
        return clamps || done + metres <= 2000;
    };

    static Spot[] Arm(float x1, float x2, float y, float z) => new[]
        { new Spot(x1,y,z), new Spot(x2,y,z), new Spot(x1,y+.2f,z+.2f), new Spot(x2,y+.2f,z+.2f) };

    static void GreetByTheHour()
    {
        string Say(float hour, string who, bool english, int turn = 0) => Greetings.Line(hour, who, english, turn);
        foreach (var (hour, chinese, other) in new[]
        {
            (0f, "夜深了", "Still up"), (4.9f, "夜深了", "Still up"), (5f, "早上好", "Good morning"), (11f, "中午好", "Good afternoon"),
            (13f, "下午好", "Good afternoon"), (18f, "晚上好", "Good evening"), (23f, "夜深了", "Still up"), (23.98f, "夜深了", "Still up")
        })
            Require(Say(hour, "Ann", false).StartsWith(chinese + "，Ann") && Say(hour, "Ann", true).StartsWith(other + ", Ann"), "greeting at " + hour);
        Require(Say(12, "Ann", false, 2) == "吃了吗，Ann？" && Say(1, "Ann", true) == "Still up, Ann?", "a question keeps its mark");
        for (int hour = 0; hour < 24; hour++)
            foreach (bool english in new[] { false, true })
            {
                var lines = new System.Collections.Generic.HashSet<string>();
                for (int turn = 0; turn < Greetings.Each; turn++)
                {
                    string plain = Say(hour, null, english, turn), named = Say(hour, "Ann", english, turn);
                    Require(plain.IndexOfAny(new[] { ',', '，', '{' }) < 0 && lines.Add(plain), "without a name: " + plain);
                    Require(named.Contains(english ? ", Ann" : "，Ann") && !named.Contains(english ? "，" : ","), "with a name: " + named);
                }
            }
    }

    static void KeysWithoutNumberPad()
    {
        void Expect(string chat, string stop, Keys c, Keys s, bool fine)
        {
            var k = new Hotkeys(chat, stop);
            Require(k.Chat == c && k.Stop == s && (k.Problem == null) == fine, $"keys '{chat}' '{stop}': {k.Chat} {k.Stop} {k.Problem}");
        }
        Expect(null, null, Keys.F9, Keys.F11, true);            // a settings file from 2.0
        Expect("", " ", Keys.F9, Keys.F11, true);
        Expect("F9", "F11", Keys.F9, Keys.F11, true);
        Expect(" k ", "insert", Keys.K, Keys.Insert, true);
        Expect("9", "0", Keys.D9, Keys.D0, true);               // the digits, not the keys with these codes
        Expect("F11", "F9", Keys.F11, Keys.F9, true);
        foreach (string bad in new[] { "banana", "F9, F10", "-1", "120", "NumPad2", "NumPad6", "Decimal", "Escape", "Shift", "None", "F99" })
        {
            Expect(bad, "F7", Keys.F9, Keys.F7, false);
            Expect("F7", bad, Keys.F7, Keys.F11, false);
        }
        Expect("K", "k", Keys.F9, Keys.F11, false);             // the same key twice
        Expect("F11", "", Keys.F9, Keys.F11, false);            // the key the other one has already
        Expect("banana", "F9", Keys.F9, Keys.F11, false);
        var keys = new Hotkeys("K", "");
        Require(keys.IsChat(Keys.K) && keys.IsStop(Keys.F11) && !keys.IsChat(Keys.F9) && !keys.IsStop(Keys.K), "each key does one thing");
        Require(keys.IsChat(Keys.K | Keys.Shift) && keys.IsStop(Keys.F11 | Keys.Control), "shift and ctrl are held while playing");
        Require(!keys.IsChat(Keys.K | Keys.Alt) && !keys.IsStop(Keys.F11 | Keys.Alt | Keys.Shift), "with alt the key belongs to another program");
        Require(Hotkeys.Name(Keys.D9) == "9" && Hotkeys.Name(Keys.F11) == "F11", "names");
    }

    static void WaitAtBarriers()
    {
        float far;
        // Quarry exit, 26 December: the pivot 4.7 m ahead and 3.4 m to the right, the arm down.
        Require(GateWatch.Across(Arm(-3, 3.4f, 4.7f, .8f), 1, 2.5f, out far) && far > 4.8f, "an arm across the way");
        Require(!GateWatch.Across(Arm(-6.5f, -2, 4.7f, .8f), 1, 2.5f, out far), "the lane next to ours");
        Require(!GateWatch.Across(Arm(3.3f, 3.5f, 4.7f, .8f), 1, 2.5f, out far), "a raised arm beside the lane");
        Require(!GateWatch.Across(Arm(-3, 3.4f, 4.7f, 3), 1, 2.5f, out far), "a raised arm above the lane");
        Require(!GateWatch.Across(Arm(-3, 3.4f, -4, .8f), 1, 2.5f, out far), "behind the car");
        Require(!GateWatch.Across(Arm(-3, 3.4f, 13, .8f), 1, 2.5f, out far), "too far ahead");

        var g = new GateWatch();
        int looks = 0, goes = 0; long stuckAt = -1;
        Func<Gate> arm = () => { looks++; return Gate.Arm; };
        for (int t=0;t<6000;t+=50) Require(g.Update(t,0,0,0,false,arm)==GateStep.None && looks==0, "do not even look at first");
        Require(g.Update(6000,0,0,0,false,arm)==GateStep.Go, "go after 6 seconds");
        g.Go(6000,0,0,8);
        Require(g.Rolling(7000,4,0,true) && g.Going, "rolling");
        Require(!g.Rolling(8000,8.1f,0,true) && !g.Going, "through");
        g.Go(9000,0,0,8);
        Require(!g.Rolling(9050,0,0,false) && !g.Going, "somebody steps in front");
        g.Go(10000,0,0,99);
        Require(g.Rolling(11000,13,0,true) && !g.Rolling(12000,14.1f,0,true), "never far");
        g.Go(20000,0,0,8);
        Require(!g.Rolling(26000,1,0,true), "does not move: give up");

        g = new GateWatch();
        for (int t=0;t<=60000 && stuckAt<0;t+=50)
        {
            var step = g.Update(t,0,0,0,false,arm);
            if (step==GateStep.Go) goes++;
            if (step==GateStep.Stuck) stuckAt = t;
        }
        Require(goes==2 && stuckAt>0 && stuckAt<20000, "two tries, then stuck soon, not after 90 s: " + stuckAt);
        g.Reset();
        goes = 0; stuckAt = -1;
        for (int t=60000;t<=90000 && stuckAt<0;t+=50)
        {
            var step = g.Update(t,0,0,0,false,arm);
            if (step==GateStep.Go) goes++;
            if (step==GateStep.Stuck) stuckAt = t;
        }
        Require(goes==1 && stuckAt>0, "one more try after a retry");
        g.Update(100000,40,0,10,false,arm);
        goes = 0;
        for (int t=100050;t<=130000;t+=50) if (g.Update(t,40,0,0,false,arm)==GateStep.Go) goes++;
        Require(goes>=2, "another barrier starts afresh");

        g = new GateWatch(); looks = 0;
        for (int t=0;t<=300000;t+=50) Require(g.Update(t,0,0,0,t%15000<100,arm)==GateStep.None && looks==0, "never at lights or in queues");
        g = new GateWatch();
        for (int t=0;t<=80000;t+=50) Require(g.Update(t,0,0,0,false,()=>Gate.None)==GateStep.None &&
                                             g.Update(t,0,0,0,false,()=>Gate.Busy)==GateStep.None, "no arm, or not free");
        g = new GateWatch(); GateStep kept = GateStep.None;
        for (int t=0;t<=6000;t+=50) kept = g.Update(t,0,0,0,false,()=>Gate.Kept);
        Require(kept==GateStep.Stuck, "no way into the army base");
    }

    static void FollowTheLine()
    {
        Func<Spot, float> onNode = s => 0;
        Spot stop = OnLine(2000);
        foreach (bool clamps in new[] { false, true })
        {
            var line = new LineFollower();
            Require(!line.Update(0, 5000, 0, LineFrom(0), onNode) && !line.On, "off until the car circles");
            line.Start(stop);
            int orders = 0;
            float lastOrder = -1000;
            for (float at = 0; at < 2000; at += 2)                  // 20 m/s, ten times a second
            {
                Spot car = OnLine(at);
                if (!line.Update((long)(at * 50), car.X, car.Y, LineFrom(at, clamps), onNode)) continue;
                orders++;
                Require(at - lastOrder >= 100, "orders far apart, at " + at);
                lastOrder = at;
                Spot expected = at + Configuration.HopM <= 2000 ? OnLine(at + Configuration.HopM) : stop;
                Require(line.Aim.To(expected.X, expected.Y) < 1, "aims along the bend, at " + at);
            }
            Require(orders >= 10 && orders <= 14, "about every 150 m: " + orders);
            Require(line.On && line.Aim.To(stop.X, stop.Y) < 1, "in the end the stop itself");
        }

        var follower = new LineFollower();
        follower.Start(stop);
        // The best point is 40 m nearer: there the line meets a node of its own side.
        Require(follower.Update(0, 5000, 0, LineFrom(0), s => Math.Abs(s.X - 5310)), "first order");
        Require(follower.Aim.To(5310, 0) < 1, "aims at a road node");
        Require(!follower.Update(1000, 5300, 0, LineFrom(300), onNode), "not again within two seconds");
        Require(follower.Update(2100, 5300, 0, LineFrom(300), onNode), "near the aim");
        Require(!follower.Update(9000, 5300, 0, LineFrom(300), onNode), "a standing car gets no new order");
        follower.Renew();
        Require(!follower.Update(9100, 5300, 0, LineFrom(300), onNode) && follower.On, "same aim, no order");

        LineFollower.Line none = (float m, out Spot s) => { s = new Spot(); return false; };
        LineFollower.Line origin = (float m, out Spot s) => { s = new Spot(); return true; };
        LineFollower.Line far = (float m, out Spot s) => { s = new Spot(-3000, 4000, 0); return true; };
        foreach (var broken in new[] { none, origin, far })
        {
            var lost = new LineFollower();
            lost.Start(stop);
            Require(!lost.Update(0, 5000, 0, broken, onNode), "the line may need a moment");
            Require(!lost.Update(4900, 5000, 0, broken, onNode) && lost.On, "still waiting");
            Require(lost.Update(5000, 5000, 0, broken, onNode) && !lost.On && lost.Aim.To(stop.X, stop.Y) < 1,
                    "no line: drive to the stop as usual");
            lost.Start(stop);
            Require(!lost.Update(0, 5000, 0, broken, onNode) && !lost.Update(3000, 5000, 0, broken, onNode), "waits");
            Require(lost.Update(4000, 5000, 0, LineFrom(0), onNode) && lost.On, "the line came in time");
            lost.Start(new Spot(5200, 0, 0));
            Require(!lost.Update(0, 5000, 0, broken, onNode) && !lost.Update(9000, 5000, 0, broken, onNode) && lost.On,
                    "close to the stop no line is needed");
        }
    }

    // Seen in the game: a locked gate 62 m from the stop. The driver was sent through it for three minutes, while the
    // purple line led round the block, 266 m.
    static void AroundTheGate()
    {
        Func<Spot, float> onNode = s => 0;
        // 90 m back down the street, then 176 m to the other side.
        Spot At(float m) => m <= 90 ? new Spot(-m, 0, 0) : new Spot(-90, m - 90, 0);
        LineFollower.Line LineAt(float done, float length) => (float m, out Spot s) =>
        {
            s = At(done + m);
            return done + m <= length;
        };
        LineFollower.Line none = (float m, out Spot s) => { s = new Spot(); return false; };
        Spot stop = At(266);
        var line = new LineFollower();
        line.Start(stop);
        Require(!line.Update(0, 0, 0, LineAt(0, 266), onNode) && line.Aim.To(stop.X, stop.Y) < 1, "as after circling: straight to the stop");
        line.Start(stop, true);
        Require(line.Close && !line.Update(0, 0, 0, none, onNode) && !line.Update(3000, 0, 0, none, onNode) && line.On, "waits for the line, however near");
        Require(line.Update(3100, 0, 0, LineAt(0, 266), onNode), "the line is there");
        Require(line.Aim.To(At(100).X, At(100).Y) < 1, "down the street, not through the gate");
        long now = 3100;
        for (float at = 0; at < 240; at += 1)
        {
            now += 100;
            Spot car = At(at);
            line.Update(now, car.X, car.Y, LineAt(at, 266), onNode);
            Require(at > 195 || line.Aim.To(stop.X, stop.Y) > 1, "not sent to the stop early, at " + at);
            Require(line.Aim.To(car.X, car.Y) <= 101 && line.Close, "aims stay close, at " + at);
        }
        Require(line.On && line.Aim.To(stop.X, stop.Y) < 1, "in the end the stop itself");

        // With a long way to go, the short aims end: they slow the car down.
        line.Start(OnLine(2000), true);
        now += 60000;
        float farAt = -1;
        for (float at = 0; at < 1000 && farAt < 0; at += 1)
        {
            now += 100;
            line.Update(now, OnLine(at).X, OnLine(at).Y, LineFrom(at), onNode);
            if (!line.Close) farAt = at;
        }
        Require(farAt >= 300 && farAt <= 350 && line.On && line.Aim.To(OnLine(farAt + 350).X, OnLine(farAt + 350).Y) < 1, "then far ahead again: " + farAt);
        line.Start(stop, true);
        Require(!line.Update(now, 0, 0, none, onNode) && line.Update(now + 5000, 0, 0, none, onNode) && !line.On && !line.Close, "no line at all");
    }

    static void GetFree()
    {
        var r = new RecoveryWatch();
        void Stand(int from, int to, bool light = false, bool queued = false)
        {
            for (int t = from; t <= to; t += 100) r.Update(t, 0, 0, 0, 800, light, queued);
        }
        Stand(0, 4900);
        Require(!r.Unexplained, "a short stop");
        Stand(5000, 9000);
        Require(r.Unexplained, "stands for no known reason");
        Stand(9100, 12000, light: true);
        Require(!r.Unexplained, "a red light");
        Stand(12100, 31900);
        Require(!r.Unexplained, "the flag for the light drops out for some seconds");
        Stand(32000, 33000);
        Require(r.Unexplained, "but not for that long");
        r.Reset();
        Stand(40000, 60000, queued: true);
        Require(!r.Unexplained, "a queue");

        var tries = new FreeTries();
        Require(tries.Again(0, 0) && tries.Again(5, 0) && !tries.Again(0, 5) && !tries.Again(0, 5), "twice at one place");
        Require(tries.Again(0, 60) && tries.Again(0, 60) && !tries.Again(0, 60), "another place");
        tries.Reset();
        Require(tries.Again(0, 60), "a new try for the leg");

        var back = new BackUp();
        back.Start(1000, 0, 0, Configuration.FreeBackM);
        Require(back.Update(4900, 0, 7.5f, false) && back.Update(6000, 0, 7.9f, false) && !back.Update(6100, 0, 8f, false), "further back");
        back.Start(1000, 0, 0, Configuration.FreeBackM);
        Require(back.Update(10000, 0, 1, false) && !back.Update(10200, 0, 1, false), "not for ever");
    }

    // A road with a node every 20 m, given by its middle line. The car keeps `offset` metres to the right of it.
    static Roadside.Nodes Road(Func<float, Spot> middle, Func<float, float> heading, int lanes, float junctionAt = -999, bool reversed = false) =>
        about =>
        {
            var near = new System.Collections.Generic.List<RoadNode>();
            for (float s = -100; s < 1000; s += 20)
                if (about.To(middle(s).X, middle(s).Y) < 35)
                    near.Add(new RoadNode(middle(s), heading(s) + (reversed ? 180 : 0), lanes, Math.Abs(s - junctionAt) < 1));
            return near.ToArray();
        };

    static bool Free(Spot lane, float heading, float edge, out Spot side)
    {
        side = Roadside.Move(lane, heading, 0, edge - 1.3f);
        return edge > 1;
    }

    static void FindARoadside()
    {
        Spot east = Roadside.Move(new Spot(0, 0, 5), 270, 10, 3);
        Require(east.To(10, -3) < .01f && east.Z == 5, "270 is east, its right is south");
        Require(Math.Abs(Roadside.Ahead(new Spot(0, 0, 0), east, 270) - 10) < .01f &&
                Math.Abs(Roadside.Right(new Spot(0, 0, 0), east, 270) - 3) < .01f, "and back");

        Func<float, Spot> straight = s => new Spot(0, s, 0);
        var car = new Spot(2.7f, 0, 0);         // northbound on the right half of a road with a lane each way
        foreach (bool reversed in new[] { false, true })
        {
            Require(Roadside.Find(car, 2, 40, 160, Road(straight, s => 0, 2, reversed: reversed), Free, out RoadSpot place), "found");
            Require(Math.Abs(place.Lane.Y - 40) < 1 && Math.Abs(place.Lane.X - 2.7f) < .2f, "the first place, in our lane");
            Require(Math.Abs(place.Side.X - 4.1f) < .2f, "0.3 m and half a car from the edge: " + place.Side.X);
            Require(Math.Abs(place.Heading % 360) < .1f, "our direction, not the one of the node");
        }
        var southbound = new Spot(-2.7f, 0, 0);
        Require(Roadside.Find(southbound, 180, 40, 160, Road(s => straight(-s), s => 0, 2), Free, out RoadSpot west) &&
                west.Side.X < -4 && west.Side.Y < -39, "southbound it is the western edge");

        // Junctions: never beyond one, nor right before it. Standing at the red light there is no place at all.
        Require(!Roadside.Find(car, 0, 40, 160, Road(straight, s => 0, 2, junctionAt: 40), Free, out _), "not beyond a junction");
        Require(!Roadside.Find(car, 0, 40, 160, Road(straight, s => 0, 2, junctionAt: 60), Free, out _), "not right before it");
        Require(Roadside.Find(car, 0, 40, 160, Road(straight, s => 0, 2, junctionAt: 100), Free, out _), "well before it");

        // Along a bend with a radius of 100 m to the left.
        Func<float, float> bend = s => (float)(s / 100 * 180 / Math.PI);
        Func<float, Spot> curve = s => new Spot((float)(100 * Math.Cos(s / 100) - 100), (float)(100 * Math.Sin(s / 100)), 0);
        Require(Roadside.Find(car, 0, 80, 200, Road(curve, bend, 2), Free, out RoadSpot round), "found in the bend");
        float radius = round.Side.To(-100, 0);
        Require(radius > 102.5f && radius < 106, "at the outer edge: " + radius);
        Require(Math.Abs(round.Heading - bend(80)) < 12, "turned with the road: " + round.Heading);

        // The first places are taken.
        Roadside.Side later = (Spot lane, float heading, float edge, out Spot side) => Free(lane, heading, edge, out side) && lane.Y > 95;
        Require(Roadside.Find(car, 0, 40, 160, Road(straight, s => 0, 2), later, out RoadSpot next) && next.Lane.Y > 95, "the next free one");
        Roadside.Side never = (Spot lane, float heading, float edge, out Spot side) => { side = lane; return false; };
        Require(!Roadside.Find(car, 0, 40, 160, Road(straight, s => 0, 2), never, out _), "none free");
        Require(!Roadside.Find(car, 0, 40, 160, about => new RoadNode[0], Free, out _), "off the road");

        // A motorway: two lanes on our side, the other side 18 m to the left, its nodes nearer along the road. Crossing road at 60 m.
        Roadside.Nodes own = Road(straight, s => 0, 2), other = Road(s => new Spot(-18, s + 9, 0), s => 180, 2),
                       cross = Road(s => new Spot(s - 200, 60, 0), s => 270, 2);
        Roadside.Nodes all = about =>
        {
            var list = new System.Collections.Generic.List<RoadNode>(other(about));
            list.AddRange(cross(about));
            list.AddRange(own(about));
            return list.ToArray();
        };
        Require(Roadside.Find(new Spot(-2.7f, 8, 0), 0, 40, 160, all, Free, out RoadSpot shoulder) &&
                Math.Abs(shoulder.Lane.X + 2.7f) < .2f && Math.Abs(shoulder.Side.X - 4.1f) < .3f, "across both lanes to our own edge");
    }

    // Drives north at 10 m/s and does what it is told. Returns the last step and what was ordered on the way.
    static bool Steers = true;
    static float LastX, LastY, AlongAt;
    static PullStep Pull(PullOver pull, PullOver.Search search, Func<PullStep, float, float> speedFor, out string orders, float seconds = 400)
    {
        orders = "";
        var last = PullStep.Search;
        float x = 0, y = 0, speed = 10;         // to the side only once it is told to, one metre in ten
        bool aside = false;
        for (long now = 0; now < seconds * 1000; now += 100)
        {
            var step = pull.Update(now, x, y, speed, search);
            if (step != PullStep.Search && step != PullStep.Busy && step != PullStep.Brake || step == PullStep.Brake && last != step)
                orders += step + " ";
            if (step != PullStep.Busy) last = step;
            LastX = x; LastY = y;
            if (step == PullStep.Stopped || step == PullStep.GaveUp) return step;
            speed = speedFor(last, y);
            if (step == PullStep.Along) AlongAt = y;
            aside = step == PullStep.Park || aside && step != PullStep.Again;
            if (aside && Steers) x = Math.Min(pull.Place.Side.X, x + Math.Max(0, speed) / 100);
            y += speed / 10;
        }
        return last;
    }

    static void StandOnTheShoulder()
    {
        // Northbound; the road ends at x = 3, the middle of a car 2 m wide would be at 4.3.
        Func<float, float, float> flat = (x, y) => 5 + y * .05f;
        Func<float, float, string> soil = (x, y) => x > 3 ? null : "Tarmac";        // what the road is made of does not matter
        string Try(Func<float, float, float> height, Func<float, float, string> refuse, Func<Spot, Spot, bool> blocked = null, float loaded = 999) =>
            Roadside.Shoulder(new Spot(4.3f, 100, 9), 0, 1, (Spot at, out float h, out string why) =>
            {
                h = height(at.X, at.Y); why = refuse(at.X, at.Y);
                return at.Y < loaded;
            }, (from, to) => blocked != null && blocked(from, to));
        Require(Try(flat, soil) == null, "room for the car, even uphill");
        Require(Try((x, y) => flat(x, y) - Math.Max(0, x - 3) * .1f, soil) == null, "slightly sloping");
        Require(Try(flat, (x, y) => x > 3 ? "ConcretePavement" : null) == "ConcretePavement", "a pavement");
        Require(Try(flat, (x, y) => x > 5 ? "Rock" : null) == "Rock", "too narrow");
        Require(Try((x, y) => flat(x, y) + (x > 3 ? .4f : 0), soil) == "uneven", "a kerb");
        Require(Try((x, y) => flat(x, y) - (x > 5 ? 1 : 0), soil) == "uneven", "a ditch");
        Require(Try((x, y) => flat(x, y) - (y > 102 ? 2 : 0), soil) == "uneven", "a hole in front");
        Require(Try(flat, soil, loaded: 101) == "no ground", "not loaded yet");
        // A post at x = 4.8: only one of the lines meets it, all along the last metres and at the height of the ground.
        Require(Try(flat, soil, (a, b) => a.X < 4.9f && b.X > 4.7f && Math.Abs(a.Y - 92) < .1f && b.Y >= 103 && Math.Abs(b.Z - flat(0, b.Y)) < .01f) == "blocked", "a post");
        Require(Try(flat, soil, (a, b) => a.X < 3) == null, "what drives on the road is not in the way");
    }

    static void StopUpAhead()
    {
        RoadSpot At(float y) => new RoadSpot(new Spot(0, y, 0), new Spot(2, y, 0), 0);
        PullOver.Search at100 = (float from, float to, out RoadSpot place) => { place = At(100); return true; };
        // Slows down on the way to the edge, and brakes when told.
        Func<PullStep, float, float> parks = (step, y) => step == PullStep.Brake ? 0 : step == PullStep.Park || step == PullStep.Along ? 5 : 10;

        var pull = new PullOver();
        Require(!pull.On, "off until asked for");
        pull.Start(0);
        Require(Pull(pull, at100, parks, out string orders) == PullStep.Stopped && orders == "Approach Park Along Brake Stopped ", "parks: " + orders);
        Require(pull.AtSide && !pull.On && Math.Abs(LastX - 2) < .5f, "at the side, and done: " + LastX);
        // This car stops at once: at 5 m/s it is told to brake 4.2 m before the place.
        Require(Math.Abs(AlongAt - 88) < 1.1f && Math.Abs(LastY - 96) < 1.1f, "straight in time, brakes in time: " + AlongAt + " " + LastY);
        Require(pull.Place.Entry.To(2, 92) < .01f && pull.Place.Beyond.To(2, 110) < .01f, "first to the edge, then along it");

        // Seen in the game: the car stops up ahead, but in its lane. That is not the roadside.
        Steers = false;
        pull.Start(0);
        Require(Pull(pull, at100, parks, out orders) == PullStep.Stopped && !pull.AtSide && Math.Abs(pull.AsideM + 2) < .01f, "still in the lane: " + pull.AsideM);
        Steers = true;

        // There is room beyond the edge.
        pull.Start(0);
        Require(pull.Update(0, 0, 0, 10, at100) == PullStep.Approach && pull.Update(7000, 0, 70, 10, at100) == PullStep.Park, "parks");
        pull.MoveTo(new Spot(4.5f, 100, 0));
        Require(pull.Place.Entry.To(4.5f, 92) < .01f && pull.Place.Lane.X == 0 && pull.On, "moved over");

        // It looks further ahead the faster the car is: 25 m more than it needs to brake.
        float nearest = 0;
        PullOver.Search none = (float from, float to, out RoadSpot place) => { place = default; nearest = from; return false; };
        pull.Start(0);
        pull.Update(0, 0, 0, 12, none);
        Require(Math.Abs(nearest - 49) < .1f, "from " + nearest);

        pull.Start(0);
        Require(Pull(pull, none, (step, y) => 10, out orders, 160) == PullStep.GaveUp && orders == "GaveUp " && !pull.On, "nothing for 1.5 km");
        pull.Start(0);
        Require(Pull(pull, none, (step, y) => 0, out _, 170) == PullStep.Search && pull.On, "a long red light");

        // The car cannot get there: something stands in the way, or it drives past. Then another place is found.
        int asked = 0;
        PullOver.Search two = (float from, float to, out RoadSpot place) => { place = At(asked++ == 0 ? 100 : 300); return true; };
        pull.Start(0);
        bool freed = false;
        long held = 0;
        Require(Pull(pull, two, (step, y) =>
        {
            if (step == PullStep.Park && !freed && y > 80) { if (++held > 90) freed = true; return 0; }
            return parks(step, y);
        }, out orders) == PullStep.Stopped && orders == "Approach Park Again Approach Park Along Brake Stopped " && pull.AtSide, "held up: " + orders);
        asked = 0;
        pull.Start(0);
        Require(Pull(pull, two, (step, y) => y > 60 && y < 200 ? 200 : parks(step, y), out orders) == PullStep.Stopped &&
                orders.EndsWith("Again Approach Park Along Brake Stopped ") && pull.AtSide && LastY > 290, "drove past: " + orders);

        // It shuffles to and fro without end: stop there, and do not claim it is at the side.
        pull.Start(0);
        Require(Pull(pull, at100, (step, y) => step == PullStep.Brake ? 0 : step == PullStep.Park && y > 80 ? (y > 82 ? -1 : 1) : 10, out orders)
                == PullStep.Stopped && orders == "Approach Park Brake Stopped " && !pull.AtSide, "shuffles: " + orders);

        // A new driving style in between: look again.
        pull.Start(0);
        Require(pull.Update(0, 0, 0, 10, at100) == PullStep.Approach, "first order");
        pull.Again();
        Require(pull.Update(600, 0, 6, 10, at100) == PullStep.Approach, "ordered again");
        pull.Stop();
        pull.Again();
        Require(!pull.On, "stays off");
    }

    static void Main()
    {
        var r = new RecoveryWatch();
        for (int t=0;t<=100000;t+=100)
            Require(r.Update(t,0,0,0,100,true)==RecoveryStep.None,"no intervention at lights");
        Require(r.StationaryMs==0,"red timer");
        Require(r.Update(100100,0,0,0,100,false)==RecoveryStep.None,"green reset");
        Require(r.Update(120099,0,0,0,100,false)==RecoveryStep.None,"light flag may drop out for a while");
        Require(r.Update(120100,0,0,0,100,false)==RecoveryStep.Replan,"replan if the car still stands");
        Require(r.Update(132100,0,0,0,100,false)==RecoveryStep.CheckReverse,"second step after a light");
        r.Reset();
        Require(r.Update(100100,0,0,0,100,false)==RecoveryStep.None,"stands without a light");
        Require(r.Update(112099,0,0,0,100,false)==RecoveryStep.None,"not early");
        Require(r.Update(112100,0,0,0,100,false)==RecoveryStep.Replan,"replan");
        Require(r.Update(118100,0,0,1.2f,100,false)==RecoveryStep.None,"wheel spin");
        Require(r.Update(124100,0,0,0,100,false)==RecoveryStep.CheckReverse,"check clearance");
        Require(r.Update(125100,0,0,0,100,false)==RecoveryStep.None,"no repeated reverse");
        Require(r.Update(190100,0,0,0,100,false)==RecoveryStep.Stuck,"fallback");
        r.Reset();
        Require(r.StationaryMs==0,"cancel resets");
        for(int t=0;t<90000;t+=1000)
            Require(r.Update(t,0,0,0,36,false)==RecoveryStep.None,"arrival has priority");
        r.Reset();
        for(int t=0;t<=100000;t+=1000)
            Require(r.Update(t,t/3000f,0,.33f,200,false)==RecoveryStep.None,"creeping forward");
        r.Reset();
        r.Update(0,0,0,0,100,false);
        r.Update(12000,0,0,0,100,false);
        r.Update(23999,0,0,0,100,true);
        Require(r.Update(24000,0,0,0,100,false)==RecoveryStep.None,"red cancels escalation");
        // Queue behind a stopped driver: patient for 120 s, then the usual steps, stuck only after 180 s.
        r.Reset();
        for (int t=0;t<120000;t+=500)
            Require(r.Update(t,0,0,0,100,false,true)==RecoveryStep.None && r.Queuing,"patient in queue");
        Require(r.Update(131000,0,0,0,100,false,true)==RecoveryStep.None && !r.Queuing,"patience ends");
        Require(r.Update(131500,0,0,0,100,false,true)==RecoveryStep.Replan,"replan after patience");
        Require(r.Update(143500,0,0,0,100,false,true)==RecoveryStep.CheckReverse,"then check clearance");
        Require(r.Update(179500,0,0,0,100,false,true)==RecoveryStep.None,"long line is not stuck");
        Require(r.Update(180000,0,0,0,100,false,true)==RecoveryStep.Stuck,"queue does not hide stuck");
        r.Reset();
        for (int t=0;t<=30000;t+=500) r.Update(t,0,0,0,100,false,true);
        Require(r.Update(41999,0,0,0,100,false,false)==RecoveryStep.None,"grace after queue moves");
        Require(r.Update(42000,0,0,0,100,false,false)==RecoveryStep.Replan,"replan if still not moving");
        Require(r.Update(119500,0,0,0,100,false,false)==RecoveryStep.CheckReverse,"second step");
        Require(r.Update(119999,0,0,0,100,false,false)==RecoveryStep.None,"90 s start when the queue ends");
        Require(r.Update(120000,0,0,0,100,false,false)==RecoveryStep.Stuck,"stuck after the queue has gone");
        // Seen in the game: 149 s in a line, then the car in front sets off. That is not "stuck".
        r.Reset();
        for (int t=0;t<=149000;t+=500)
            Require(r.Update(t,0,0,0,100,false,true)!=RecoveryStep.Stuck,"long line");
        Require(r.Update(149200,0,0,0,100,false,false)==RecoveryStep.None,"the line begins to move");
        Require(r.Update(152000,2.5f,0,3,100,false,false)==RecoveryStep.None && r.StationaryMs==0,"and so do we");
        r.Reset();
        for (int t=0;t<180000;t+=500)
            Require(r.Update(t,0,0,0,100,false,t%2000<1000)!=RecoveryStep.Stuck,"flickering queue");
        Require(r.Update(180000,0,0,0,100,false,true)==RecoveryStep.Stuck,"does not hide stuck either");
        // Seen in the game: after a crash the driver rocked 2-3 m to and fro, and each move restarted the timers.
        r.Reset();
        var steps = new System.Collections.Generic.List<string>();
        for (int t=0;t<=91000;t+=100)
        {
            var step = r.Update(t, t/5000%2*2.5f, 0, t%5000<1000 ? 1 : 0, 800, false);
            if (step != RecoveryStep.None) steps.Add(t + step.ToString());
        }
        Require(steps.Count==6 && steps[0]=="16000CheckReverse" && steps[5]=="91000Stuck", "rocking: " + string.Join(" ", steps));
        Require(r.Update(91100,6,0,0,800,false)==RecoveryStep.None && !r.Rocking && r.HeldMs==0,"got away");
        r.Reset();
        for (int t=0;t<=170000;t+=100)
            Require(r.Update(t,t/5000%2*2.5f,0,0,800,false,true)==RecoveryStep.None,"shuffling in a queue is not rocking");
        for (int t=170100;t<=300000;t+=100)
            Require(r.Update(t,t/5000%2*2.5f,0,0,800,true)==RecoveryStep.None,"nor is it at a red light");
        r.Reset();
        for (int t=0;t<80000;t+=100)
            Require(r.Update(t,t/5000%2*2.5f,0,0,30,false)==RecoveryStep.None,"arrival has priority while rocking");
        // Seen in the game: held against a bollard, the car backed up 2 m and drove into it again.
        var back = new BackUp();
        Require(!back.Update(0,0,0,false),"not asked to back up");
        back.Start(1000,10,20);
        Require(back.Going && back.Update(1500,10,21,false) && back.Update(2500,10,23,false),"keeps backing up");
        Require(!back.Update(2800,10,23.5f,false) && !back.Going && back.Gone(10,23.5f)==3.5f,"far enough");
        back.Start(1000,0,0);
        Require(back.Update(4900,0,.1f,false) && !back.Update(5000,0,.1f,false),"held from behind too");
        back.Start(1000,0,0);
        Require(!back.Update(1100,0,0,true) && !back.Update(1200,0,0,false),"a light ends it");
        r.Reset(); back.Reset();
        float at = 0; long stuckAt = 0; int backed = 0;
        for (long t=0;t<=120000 && stuckAt==0;t+=100)
        {
            if (back.Going) { at += .2f; if (back.Update(t,at,0,false)) continue; }
            var step = r.Update(t, at, 0, at > 0 ? 1 : 0, 800, false);
            if (at > 0) at = System.Math.Max(0, at - .5f);
            if (step == RecoveryStep.CheckReverse) { back.Start(t, at, 0); backed++; }
            if (step == RecoveryStep.Stuck) stuckAt = t;
        }
        Require(backed >= 3 && stuckAt > 0 && stuckAt <= 95000, "backing up does not put off \"stuck\": " + backed + " " + stuckAt);
        // Seen in the game: behind a guard rail the car slid 35 m in three and a half minutes, rocking all the time.
        var pen = new PenWatch();
        r.Reset();
        long penAt = -1;
        for (int t=0;t<=240000 && penAt<0;t+=100)
        {
            float x = t/1000f*0.16f + t/5000%2*2.5f;
            Require(r.Update(t,x,0,t%5000<1000 ? 1 : 0,800,false)!=RecoveryStep.Stuck,"the small circle misses it");
            if (pen.Update(t,x,0,false,false)) penAt = t;
        }
        Require(penAt==180000,"slides along a rail: stuck after 3 minutes, not " + penAt);
        pen.Reset(); penAt = -1;
        for (int t=0;t<=240000 && penAt<0;t+=100) if (pen.Update(t,0,0,false,true)) penAt = t;
        Require(penAt==90000,"sooner on the second try: " + penAt);
        pen.Reset();
        for (int t=0;t<=900000;t+=100) Require(!pen.Update(t,t/1000f*0.25f,0,false,false),"slow, but it gets away");
        pen.Reset();
        for (int t=0;t<=900000;t+=100) Require(!pen.Update(t,0,0,true,false),"lights and queues do not count");
        pen.Reset();
        for (int t=0;t<=170000;t+=100) pen.Update(t,0,0,false,false);
        Require(!pen.Update(600000,0,0,false,false) && pen.HeldMs==170000,"nor does time parked at the roadside");
        Require(!pen.Update(600100,41,0,false,false) && pen.HeldMs==0,"got away from the rail");
        var slow = new SlowWatch();
        var repairs = new System.Collections.Generic.List<int>();
        for (int t=0;t<=300000;t+=100) if (slow.Update(t, 4, false)) repairs.Add(t);
        Require(string.Join(" ", repairs)=="45000 165000 285000","a car that creeps is repaired: " + string.Join(" ", repairs));
        slow = new SlowWatch();
        for (int t=0;t<=300000;t+=100)
        {
            Require(!slow.Update(t, 4, true), "slow in a queue or at a light");
            Require(!slow.Update(t, 0, false), "standing");
        }
        for (int t=300000;t<=600000;t+=100) Require(!slow.Update(t, t%40000<1000 ? 12 : 4, false), "it can still go fast");
        Require(!DriveOrder.SendAgain(false, false, 130, 600000), "a moving car is left alone, also on a detour");
        Require(!DriveOrder.SendAgain(false, false, 0, 30000), "standing for a moment");
        Require(DriveOrder.SendAgain(false, false, 0, 30001), "standing for long");
        Require(DriveOrder.SendAgain(false, true, 0, 6000) && DriveOrder.SendAgain(false, true, 50, 6000), "the driver gave up");
        Require(!DriveOrder.SendAgain(true, true, 0, 600000), "lights and queues");
        FollowTheLine();
        WaitAtBarriers();
        FindARoadside();
        StandOnTheShoulder();
        StopUpAhead();
        var w = new ArrivalWatch();
        for (int t=0;t<=100000;t+=100)
            Require(!w.Update(t, 34, 0, 0, 0, true), "red light");
        Require(w.ParkedMs == 0, "red light timer");
        for (int t=101000;t<=125000;t+=100)
            Require(!w.Update(t,48.4f,0,0,0,false), "outside ring");
        Require(!w.Update(126000,41.4f,11.9f,7,0,false), "departing");
        Require(!w.Update(127000,34.4f,2.9f,14,0,false), "entering");
        Require(!w.Update(128000,33,0,15,0,false), "start");
        Require(!w.Update(145999,33,0,15,0,false), "before threshold");
        Require(w.Update(146000,33,0,15,0,false), "parked");
        Require(!w.Update(146005,33,0.5f,15,0,false), "motion resets");
        w.Update(147000,32,0,15,0,false);
        Require(!w.Update(166000,31,0.1f,16.5f,0,false), "creep resets");
        w.Reset();
        Require(w.ParkedMs == 0, "reset");
        // Seen in the game: the driver ends the trip 36 m short, and the car stood there for 18 s.
        Require(!w.Update(200000,36,0,0,0,false,true), "a moment to settle");
        Require(w.Update(201000,36,0,0,0,false,true), "the driver is done");
        w.Reset();
        for (int t=202000;t<=220000;t+=500)
            Require(!w.Update(t,45,0,0,0,false,true) && !w.Update(t,36,0,0,0,true,true), "not outside the ring, not at a light");
        int[] targets={50,80,120,180};
        float[] levels={.05f,.20f,.40f,.95f};
        for(int i=0;i<4;i++){
            var p=DriveProfile.All[i];
            Require(DriveProfile.Find(p.Id)==i && p.Kmh==targets[i] && p.Aggression==levels[i], "profile");
            Require(((p.Flags & 128)!=0)==(i<3),"traffic lights");
            Require(((p.Flags & 4)!=0)==(i==3) && ((p.Flags & 1)!=0)==(i<3),"queues behind others");
            Require(((p.Flags & 262144)!=0)==(i==3),"stays on its side of a motorway");
        }
        Require(DriveProfile.Find("invalid")==-1, "reject unknown");
        GreetByTheHour();
        AroundTheGate();
        GetFree();
        KeysWithoutNumberPad();
        Console.WriteLine("Driving profiles + recovery + arrival regression PASS");
    }
}

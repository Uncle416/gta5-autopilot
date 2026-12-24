using System;
using GTA5AutoPilot;

class DrivingRulesTest
{
    static void Require(bool ok, string name) { if (!ok) throw new Exception(name); }
    static void Main()
    {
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
        int[] targets={50,80,120,180};
        float[] levels={.05f,.20f,.55f,.95f};
        for(int i=0;i<4;i++){
            var p=DriveProfile.All[i];
            Require(DriveProfile.Find(p.Id)==i && p.Kmh==targets[i] && p.Aggression==levels[i], "profile");
            Require(((p.Flags & 128)!=0)==(i<3),"traffic lights");
        }
        Require(DriveProfile.Find("invalid")==-1, "reject unknown");
        Console.WriteLine("Driving profiles + arrival regression PASS");
    }
}

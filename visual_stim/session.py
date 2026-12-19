from __future__ import annotations

from pathlib import Path
from shutil import copyfile, copytree

import pandas as pd
import numpy as np

from common_utils import file_utils, math_utils

from visual_stim.base import BaseMeta
from visual_stim.configs import *
from visual_stim.constants import *
from visual_stim.trial import Trial

class Session(BaseMeta):
    """
    Represents a single session, mainly its behavioural data.
    """

    def __init__(self, date=None, data_dir=None, meta_path=None, cache_dir=None,
                 backup=None):
        self.mouse_id = meta_path.name.split("_")[-2]
        self.name = f"{date}_az_{self.mouse_id}"
        super().__init__(meta_path, name=self.name)
        self.cache_dir = cache_dir
        self.backup = backup
        self.data_dir = data_dir
        self.meta_path = meta_path

        self.HAS_SYNC = ["MovieStartSync", "MovieEndSync", "E"]
        if int(date) > SYNC_CHANGE_DATE:
            self.HAS_SYNC.insert(0, "PreMovieGray")


    @classmethod
    def get_session(cls, mouse_dir=None, date=None, cache_dir=None, backup=None):
        """
        Initialise a Session object from behavioural data file.

        params
        ===
        mouse_dir: str, directory to behavioural training data of a session
        from a experimental mouse.
        """
        if mouse_dir is None or date is None:
            raise ValueError("mouse_dir and date must be provided.")

        mouse_dir = Path(mouse_dir)

        if not mouse_dir.is_dir():
            raise NotADirectoryError(
                f"Mouse directory does not exist or is not a directory: {mouse_dir}"
            )

        ses_dir = mouse_dir / date
        matches = sorted(ses_dir.glob(f"*{date}*meta*"))

        if not matches:
            raise FileNotFoundError(
                f"No metadata matching '*{date}*meta*' found in {ses_dir}"
            )

        if len(matches) > 1:
            raise ValueError(
                f"Multiple metadata matches for session {date!r}: {matches}"
            )

        return cls(
            date=date,
            data_dir=ses_dir,
            meta_path=matches[0],
            cache_dir=cache_dir,
            backup=backup,
        )

    
    def find_file(self, name: str, copy: bool=True) -> Optional[Path]:
        """
        Finds the specified file, looking for it in the processed folder, interim
        folder, and then raw folder in that order. If the the file is only found in the
        raw folder, it is copied to the interim folder and uncompressed if required.

        Parameters
        ----------
        name : str or pathlib.Path
            The basename of the file to be looked for.

        copy : bool, optional
            Normally files are copied from raw to interim. If this is False, raw files
            will be decompressed in place but not copied to the interim folder.

        Returns
        -------
        pathlib.Path : the full path to the desired file in the correct folder.

        """
        backup = self.backup / name
        cache = self.cache_dir / name

        if hasattr(self, "backup") and backup.exists()\
            and (not cache.exists()):
            if copy:
                logging.info(
                    f"\n    {self.name}: Copying {name} to local cache"
                )

                cache.parent.mkdir(parents=True, exist_ok=True)
                try:
                    copyfile(backup, cache)
                except IsADirectoryError:
                    copytree(backup, cache)
            return cache

        elif cache.exists() and hasattr(self, "backup")\
            and (not backup.exists()):
            if copy:
                logging.info(
                    f"\n    {self.name}: Copying {name} to cache backup"
                )

                backup.parent.mkdir(parents=True, exist_ok=True)
                try:
                    copyfile(cache, backup)
                except IsADirectoryError:
                    copytree(cache, backup)
            return cache

        elif cache.exists() or backup.exists():
            return cache

        elif (not cache.exists())\
            and ((not cache.exists()) or (not hasattr(self, "backup"))):
            return None

        else:
            return None


    def get_trials(self):
        data, meta = self.concat_raw_data()
        return data, meta


    def concat_raw_data(self):
        """
        Write getting trial data as a separate function to deal with .mat file
        so that the same code can be reused.

        return
        ===
        output: 
        """
        # get directories
        data_path = self.find_file(
            f"trials/{self.mouse_id}_{self.date}_trials.h5"
        )
        meta_path = self.find_file(
            f"trials/{self.mouse_id}_{self.date}_trial_meta.h5"
        )

        try:
            data = file_utils.read_hdf5(data_path)
            meta = file_utils.read_hdf5(meta_path)
            logging.info(
                f"\n> Concatenated trials of {self.mouse_id} "
                f"{self.date} is loaded."
            )

        except (NameError, FileNotFoundError, NotImplementedError):
            data_path = self.cache_dir /\
                f"trials/{self.mouse_id}_{self.date}_trials.h5"
            meta_path = self.cache_dir /\
                f"trials/{self.mouse_id}_{self.date}_trial_meta.h5"

            logging.warning(
                f"\n> Concatenated trials not found for {self.mouse_id}, "
                   f"{self.date} extract now.")

            data, meta = self._concat_raw_data()
            file_utils.write_hdf5(data_path, data)
            file_utils.write_hdf5(meta_path, meta)

            self.find_file(
                f"trials/{self.mouse_id}_{self.date}_trials.h5"
            )
            self.find_file(
                f"trials/{self.mouse_id}_{self.date}_trial_meta.h5"
            )

        except (KeyError, ValueError, OSError) as e:
            logging.error(f"\nError loading HDF5 file: {e}")
            raise

        return data, meta


    def _concat_raw_data(self):
        from visual_stim.base import StimulusType
        stim_types = [mem.name.lower() for mem in list(StimulusType)]

        data = dict(zip(stim_types, [[], [], [], []]))
        meta = {}
        for t, trial_path in enumerate(self.trial_paths):
            # initiate trial object
            trial = Trial.get_trial(
                session_meta=self.meta,
                session_date=self.date,
                data_path=trial_path,
            )
            # reserve trial id for pre stim dark
            # NOTE pre dark trial id being 0
            trial_data, trial_meta = trial.extract_data(t+1)

            data[trial.stim_type].append(trial_data)
            meta[t+1] = trial_meta

        # concat data and remove empty
        data = {
            key: pd.concat(frames, axis=0)
            for key, frames in data.items()
            if len(frames) > 0
        }

        # concat meta
        meta_df = (
            pd.DataFrame(meta)
            .rename_axis(index="attribute", columns="trial_id")
        ).T
        # recover numeric types where possible
        meta_df = meta_df.infer_objects()

        return data, meta_df

        # NOTE that the timestamp zeros at the beginning of each trial, and they
        # are the START of the segment (i.e., if we have timestamps of 0.02,
        # 1.05 for black and gray, black started at 0.02 and lasted for 1.03s)


    def sync_streams(self, SAMPLE_RATE, sync_idx, rec_duration):
        """
        upsample vr data to synchronise with neural data.

        params
        ===
        SAMPLE_RATE: int, target sampling rate.

        sync_idx: array like, index of sync pulse in the reference data stream.

        return
        ===
        output: pd dataframe of upsampled vr data. its index is in
            reference data stream, and its time_in_reference = index/SAMPLE_RATE.
        """
        synced_path = self.cache_dir / "synched" / f"{self.name}_vis_synced.h5"
        synced_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            synced = file_utils.read_hdf5(synced_path)
            logging.info(f"\n> synced data of {self.name} loaded.")

        except:
            logging.info(f"\n> Synchronising behaviour with neural of "
                        f"session {self.name}...")
            synced = self._sync_streams(SAMPLE_RATE, sync_idx, rec_duration)
            file_utils.write_hdf5(synced_path, synced)
            self.find_file(f"synched/{self.name}_vis_synced.h5")

        return synced


    def _sync_streams(self, SAMPLE_RATE, sync_idx, rec_duration):
        data, meta = self.get_trials()

        # identify start of trials by ~900ms long pulse
        trial_starts = np.where(
            ((np.diff(sync_idx) > 0.9*SAMPLE_RATE)
            & (np.diff(sync_idx) < 0.95*SAMPLE_RATE))
        )[0] + 1

        if (self.mouse_id == "FRCN00") and (self.date == "20260916"):
            # trials with incorrect number of syncs and data not saved
            bad_trials = [6, 7]
        elif (self.mouse_id == "FRCN05") and (self.date == "20260923"):
            # trials with incorrect number of syncs and data not saved
            weird_starts = np.where(
                ((np.diff(sync_idx) > 1*SAMPLE_RATE)
                & (np.diff(sync_idx) < 1.45*SAMPLE_RATE))
                )[0][:-1] + 1
            temp = np.append(trial_starts, weird_starts)
            temp.sort()
            trial_starts = temp
            bad_trials = np.where(np.isin(trial_starts, weird_starts))[0]

        trial_onset_off_idx = sync_idx[trial_starts]
        trial_onset_idx = sync_idx[trial_starts-1]

        output = {key: [] for key in data}
        # check number of sync pulses in between, compare it to meta
        i = 1
        for t, idx in enumerate(trial_onset_off_idx):
            if ("bad_trials" in locals()) and (t in bad_trials):
                logging.warning(f"\n> Skipping bad sync start {t}")
                continue

            # get trial stim type and its data
            stim_type = meta.loc[i, "stim_type"]
            trial_data = data[stim_type].query("trial_id == @i").copy()

            # get sync pulses of current trial
            if t + 1 == trial_onset_idx.size:
                # for last trial
                trial_syncs = sync_idx[sync_idx > idx]
            else:
                trial_syncs = sync_idx[
                    (sync_idx > idx) & (sync_idx < trial_onset_idx[t+1])
                ]

            # NOTE nov 30 2026
            # here we r making a BIG assumption that the last pulse onset and
            # the trial end time in matlab are the same, which might not be.
            # this needs to be optimised in the future

            if stim_type in ["retinotopy", "gratings"]:
                spatial_freq = meta.loc[i, "spatial_frequency"]
                trial_data["spatial_freq"] = spatial_freq

                # double check number of trial syncs
                if "retinotopy" in stim_type:
                    # 3 rows * 4 cols * 8 gratings + 1 end = 97
                    assert trial_syncs.size == 97 * 2
                if "gratings" in stim_type:
                    # 12 gratings + 11 between gray + 2 pre & post gray + 2 pre
                    # & post black + 1 end = 28
                    assert trial_syncs.size == 28 * 2

                in_ref = self._sync_gratings(
                    SAMPLE_RATE,
                    trial_data,
                    trial_syncs,
                )

            elif "movie" in stim_type:
                assert meta.loc[i, "movie_type"] is not np.nan
                trial_data["movie_type"] = meta.loc[i, "movie_type"]
                in_ref = self._sync_movie(
                    SAMPLE_RATE,
                    trial_data,
                    trial_syncs,
                )

            # extend the index
            full_ref = np.arange(
                in_ref.index[0],
                in_ref.index[-1]+1,
            )

            # get timestamps
            timestamps = math_utils.interpolate_1d(
                x=in_ref.index,
                y=in_ref.time,
                xnew=full_ref,
                kind="linear",
            )

            cols = []
            for col in in_ref.columns[1:]:
                cols.append(
                    in_ref[col].reindex(full_ref, method="ffill")
                )
            df = pd.concat(cols, axis=1)

            df["matlab_time"] = timestamps
            # move matlab timestamps to first col
            df = (
                df[["matlab_time"]
                + [col for col in df.columns if col != "matlab_time"]]
            )

            output[stim_type].append(df)
            # manually log i to skip broken trials
            i += 1

        # concat data and remove empty
        synced = {
            key: pd.concat(frames, axis=0)
            for key, frames in output.items()
            if len(frames) > 0
        }

        # pre stim dark ends before the rise of first sync pulse
        pre_dark_off = sync_idx[0] - 1
        pre_dark_on = pre_dark_off - DARK_DURATION * SAMPLE_RATE
        if pre_dark_on < 0:
            pre_dark_on = 0

        # post stim dark starts after the fall of last sync pulse
        post_dark_on = sync_idx[-1] + 1
        post_dark_off = post_dark_on + DARK_DURATION * SAMPLE_RATE
        if post_dark_off > rec_duration:
            post_dark_off = rec_duration

        dark_idx = [[pre_dark_on, pre_dark_off], [post_dark_on, post_dark_off]]

        darks_ls = []
        dark_trial_id = [0, i]
        for l, ls in enumerate(dark_idx):
            # extend the index
            length = np.diff(ls)[0] + 1
            dark = pd.DataFrame(
                np.full(
                    (length, output["retinotopy"][0].shape[1]),
                    np.nan,
                ),
                index=np.arange(ls[0], ls[1]+1),
                columns=output["retinotopy"][0].columns,
            )
            dark.trial_id = dark_trial_id[l]
            # create df
            darks_ls.append(dark)

        darks = pd.concat(darks_ls)
        darks["status"] = "black"

        synced["dark"] = darks

        # concat data and sort by time
        df = pd.concat(
            synced,
            names=["stim_type", "timestamp"],
        ).reset_index("stim_type").sort_index()

        return df


    def _sync_gratings(self, SAMPLE_RATE, data, syncs):
        """
        retinotopy sync: total num of gratings + 1 end
        trial time 0 -> 50ms pulse sent -> screen flip, and we do not know
        """
        # get latency between sync pulse and trial matlab timestamp
        ref_trial_duration =\
            (syncs[-2] - syncs[0]) / SAMPLE_RATE
        latency = ref_trial_duration - data.time.iloc[-1]
        data["latency"] = latency

        # correct trial time by latency
        corrected_time = data.time + latency

        # convert to ref idx
        synced_idx = (
            np.round(corrected_time.values * SAMPLE_RATE).astype(int)
            + syncs[0]
        )
        data.index = synced_idx

        if np.isin(["col", "row"], data.columns).all():
            # correct end screen col & row id 
            data.loc[data.status.eq("end"),["col", "row"]] = 0

        return  data


    def _sync_movie(self, SAMPLE_RATE, data, syncs):
        """
        Before Sept 29 2026, we have three reference points: movie start sync,
        movie end sync, and end.
        After Sept 29 2026, we have four: also pre movie gray sync.
        """
        assert syncs.size == len(self.HAS_SYNC) * 2

        sync_idx = np.where(data.event.isin(self.HAS_SYNC))[0]
        no_sync_idx = np.where(~data.event.isin(self.HAS_SYNC))[0]

        # zero matlab timestamps at first sync pulse
        zeroed = data.time - data.loc[sync_idx[0], "time"]

        idx = np.zeros(data.shape[0]).astype(int)
        # at sync pulse, use sync pulse as index 
        idx[sync_idx] = np.round(
            zeroed.iloc[sync_idx] * SAMPLE_RATE + syncs[0]
        )
        
        # without sync pulse, use timestamp as index
        idx[no_sync_idx] = np.round(
            (zeroed.loc[no_sync_idx] * SAMPLE_RATE + syncs[0]).values
        )
        # make sure all indices are unique
        if not np.unique(idx).shape == idx.shape:
            in_no_sync = np.where(np.isin(idx[no_sync_idx], idx[sync_idx]))[0]
            in_sync = np.where(np.isin(idx[sync_idx], idx[no_sync_idx]))[0]
            # we also need to check if the sync ref is before or after the
            # repeated idx, before then +1, after then -1
            if no_sync_idx[in_no_sync] < sync_idx[in_sync]:
                idx[no_sync_idx[in_no_sync]] = idx[no_sync_idx[in_no_sync]] - 1
            elif no_sync_idx[in_no_sync] > sync_idx[in_sync]:
                idx[no_sync_idx[in_no_sync]] = idx[no_sync_idx[in_no_sync]] + 1

        data.index = idx

        # log latency in second
        latency = np.full(data.shape[0], np.nan)
        latency[sync_idx] = (
            (syncs[::2] - syncs[0]) / SAMPLE_RATE
            - zeroed.iloc[sync_idx]
        ).values
        data["latency"] = latency

        return  data

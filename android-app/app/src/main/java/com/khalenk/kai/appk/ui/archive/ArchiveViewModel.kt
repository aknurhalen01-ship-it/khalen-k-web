package com.khalenk.kai.appk.ui.archive

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.khalenk.kai.appk.data.AnalysisEntity
import com.khalenk.kai.appk.data.ArchiveRepository
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

@HiltViewModel
class ArchiveViewModel @Inject constructor(private val repo: ArchiveRepository) : ViewModel() {

    val items: StateFlow<List<AnalysisEntity>> = repo.all.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    private val _opened = MutableStateFlow<AnalysisEntity?>(null)
    val opened: StateFlow<AnalysisEntity?> = _opened.asStateFlow()

    fun open(item: AnalysisEntity) {
        _opened.value = item
    }

    fun close() {
        _opened.value = null
    }

    fun delete(id: Long) {
        viewModelScope.launch {
            repo.delete(id)
            if (_opened.value?.id == id) _opened.value = null
        }
    }

    /** «Очистить весь архив безвозвратно». */
    fun clearAll() {
        viewModelScope.launch {
            repo.clearAll()
            _opened.value = null
        }
    }
}
